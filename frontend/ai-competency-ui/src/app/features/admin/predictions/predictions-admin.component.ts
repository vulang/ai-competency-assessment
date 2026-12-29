import { Component, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { LEVELS } from '../../../core/cv/annotation-display';
import { STAFF_PURPOSES } from '../../../core/cv/cv-display';
import { PredictionService } from '../../../core/cv/prediction.service';
import { PREDICTION_ERRORS, predictionError } from '../../../core/cv/profile-display';
import {
  ModelBundle, PredictionDetail, PredictionFeedback, PredictionFilter, PredictionRow, PredictionSummary, ProfileGroup
} from '../../../models/prediction.model';
import { EvidenceViewerComponent } from '../../../shared/ui/evidence-viewer/evidence-viewer.component';

type Tab = 'predictions' | 'models';

/**
 * Staff view of CV analysis (thesis §2.15, §3.11): predictions with evidence and corrected levels, and the
 * model registry with activation and rollback.
 */
@Component({
  selector: 'app-predictions-admin',
  standalone: true,
  imports: [CommonModule, EvidenceViewerComponent],
  templateUrl: './predictions-admin.component.html'
})
export class PredictionsAdminComponent {
  private readonly service = inject(PredictionService);

  readonly purposes = STAFF_PURPOSES;
  readonly levels = LEVELS;
  readonly errors = PREDICTION_ERRORS;
  readonly statuses = ['Queued', 'Processing', 'Done', 'Failed'];
  readonly tiers = ['branch_e', 'tier3', 'tier1', 'tier0'];

  tab = signal<Tab>('predictions');
  purpose = signal('');
  filter = signal<PredictionFilter>({ status: '', tier: '', needsReview: '' });
  summary = signal<PredictionSummary | null>(null);
  rows = signal<PredictionRow[] | null>(null);
  detail = signal<PredictionDetail | null>(null);
  selectedCode = signal<string | null>(null);
  draftLevel = signal(0);
  draftNote = signal('');
  models = signal<ModelBundle[]>([]);
  error = signal<string | null>(null);
  message = signal<string | null>(null);

  selected = computed(() => this.detail()?.groups.find(g => g.code === this.selectedCode()) ?? null);

  constructor() {
    this.loadSummary();
    this.loadModels();
  }

  loadSummary(): void {
    this.service.summary().subscribe({ next: summary => this.summary.set(summary) });
  }

  setFilter(change: Partial<PredictionFilter>): void {
    this.filter.update(filter => ({ ...filter, ...change }));
  }

  loadPredictions(): void {
    this.clear();
    if (!this.purpose()) { this.error.set(PREDICTION_ERRORS['purpose_required']); return; }
    this.service.predictions(this.purpose(), this.filter()).subscribe({
      next: rows => this.rows.set(rows),
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not load the analyses.'))
    });
  }

  open(row: { id: string }): void {
    this.clear();
    this.service.prediction(row.id, this.purpose()).subscribe({
      next: detail => {
        this.detail.set(detail);
        const first = detail.groups.find(g => g.status === 'NEEDS_REVIEW') ?? detail.groups[0];
        if (first) this.select(first); else this.selectedCode.set(null);
      },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not open the analysis.'))
    });
  }

  feedbackFor(code: string): PredictionFeedback | null {
    return this.detail()?.feedback.find(f => f.group === code) ?? null;
  }

  select(group: ProfileGroup): void {
    const saved = this.feedbackFor(group.code);
    this.selectedCode.set(group.code);
    this.draftLevel.set(saved?.level ?? group.details?.predictedLevel ?? 0);
    this.draftNote.set(saved?.note ?? '');
  }

  saveFeedback(): void {
    const [detail, group] = [this.detail(), this.selected()];
    if (!detail || !group) return;
    this.clear();
    this.service.saveFeedback(detail.id, group.code, this.draftLevel(), this.draftNote()).subscribe({
      next: saved => {
        this.detail.set({ ...detail, feedback: [...detail.feedback.filter(f => f.group !== saved.group), saved] });
        this.message.set(`Corrected level saved: ${group.nameEn} = ${saved.level}.`);
      },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not save the corrected level.'))
    });
  }

  analyzeAgain(row: PredictionRow): void {
    this.clear();
    this.service.requestAnalysis(row.cvId).subscribe({
      next: () => { this.loadPredictions(); this.loadSummary(); this.message.set('A new analysis was queued with the active model.'); },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not queue the analysis.'))
    });
  }

  loadModels(): void {
    this.service.models().subscribe({
      next: models => this.models.set(models),
      error: () => this.error.set('Could not load the model registry.')
    });
  }

  sync(): void {
    this.clear();
    this.service.syncModels().subscribe({
      next: result => {
        this.message.set(result.registered.length ? `Registered: ${result.registered.join(', ')}.` : 'No new versions were found.');
        const problems = [
          ...result.changed.map(v => `${v} was changed after registration and will be refused`),
          ...result.invalid.map(v => `${v} has no valid manifest`)
        ];
        if (problems.length) this.error.set(`${problems.join('; ')}.`);
        this.loadModels();
      },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not read the model storage.'))
    });
  }

  activate(model: ModelBundle): void {
    if (!confirm(`Use ${model.version} for all new CV analyses?`)) return;
    this.clear();
    this.service.activateModel(model.version).subscribe({
      next: result => {
        this.message.set(`${result.version} is active${result.previous ? `; ${result.previous} can be activated again to roll back` : ''}.`);
        this.loadModels();
      },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not activate the version.'))
    });
  }

  entries(record: Record<string, number>): [string, number][] {
    return Object.entries(record).sort((a, b) => b[1] - a[1]);
  }

  duration(ms: number | null): string {
    if (ms === null) return '—';
    return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
  }

  private clear(): void {
    this.error.set(null);
    this.message.set(null);
  }
}
