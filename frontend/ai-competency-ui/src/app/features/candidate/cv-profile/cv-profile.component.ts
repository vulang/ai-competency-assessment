import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { CvService } from '../../../core/cv/cv.service';
import { PredictionService } from '../../../core/cv/prediction.service';
import {
  ANALYSIS_IN_PROGRESS, Language, PROFILE_TEXT, evidenceSegments, outcomeLabel, predictionError
} from '../../../core/cv/profile-display';
import { CvProfile, ProfileEvidence, ProfileGroup, ProfileIndicator } from '../../../models/prediction.model';
import { EvidenceViewerComponent } from '../../../shared/ui/evidence-viewer/evidence-viewer.component';

const POLL_MS = 3000;

/** A participant's seven-group profile with its evidence and next steps (thesis §2.11, Appendix J). */
@Component({
  selector: 'app-cv-profile',
  standalone: true,
  imports: [CommonModule, RouterLink, EvidenceViewerComponent],
  templateUrl: './cv-profile.component.html',
  styleUrl: './cv-profile.component.scss'
})
export class CvProfileComponent {
  private readonly predictions = inject(PredictionService);
  private readonly cvs = inject(CvService);
  private readonly id = inject(ActivatedRoute).snapshot.paramMap.get('id')!;
  private timer: ReturnType<typeof setTimeout> | null = null;

  language = signal<Language>('vi');
  profile = signal<CvProfile | null>(null);
  text = signal<string | null>(null);
  selectedCode = signal<string | null>(null);
  error = signal<string | null>(null);

  t = computed(() => PROFILE_TEXT[this.language()]);
  pending = computed(() => ANALYSIS_IN_PROGRESS.includes(this.profile()?.status ?? ''));
  selected = computed(() => this.profile()?.groups.find(g => g.code === this.selectedCode()) ?? null);
  suggestions = computed(() => (this.profile()?.groups ?? []).filter(g => g.missingIndicators.length));

  constructor() {
    inject(DestroyRef).onDestroy(() => { if (this.timer) clearTimeout(this.timer); });
    this.load();
  }

  load(): void {
    this.predictions.profile(this.id).subscribe({
      next: profile => {
        this.error.set(null);
        this.profile.set(profile);
        if (this.pending()) this.timer = setTimeout(() => this.load(), POLL_MS);
        if (profile.status !== 'Done') return;
        this.selectedCode.set(profile.groups.find(g => g.evidence.length)?.code ?? null);
        this.cvs.get(this.id).subscribe({
          next: detail => this.text.set(detail.text),
          error: () => this.error.set('Could not open the CV.')
        });
      },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not load the profile.'))
    });
  }

  retry(): void {
    this.predictions.analyze(this.id).subscribe({
      next: () => this.load(),
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not request an analysis.'))
    });
  }

  name(group: ProfileGroup): string {
    return this.language() === 'vi' ? group.nameVi : group.nameEn;
  }

  indicatorText(indicator: ProfileIndicator): string {
    return this.language() === 'vi' ? indicator.textVi : indicator.textEn;
  }

  outcome(group: ProfileGroup): string {
    return outcomeLabel(group, this.language());
  }

  quote(evidence: ProfileEvidence): string {
    const text = this.text();
    return text ? evidenceSegments(text, [evidence]).find(s => s.evidence.length)?.text.trim() ?? '' : '';
  }
}
