import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterLink } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { CvService } from '../../../core/cv/cv.service';
import {
  ACCEPTED_TYPES, BLOCKING_FLAGS, FLAG_TEXT, IN_PROGRESS, cvError, errorText, formatBytes, sectionBlocks, tokenSegments,
  uploadProblem
} from '../../../core/cv/cv-display';
import { PredictionService } from '../../../core/cv/prediction.service';
import { ANALYSIS_IN_PROGRESS, predictionError } from '../../../core/cv/profile-display';
import { CvConsentState, CvDetail, CvSummary } from '../../../models/cv.model';

/**
 * A participant's CVs (thesis §2.4.3): consent first, then upload, processing status and the
 * de-identified text kept for research. The competency profile has its own page.
 */
@Component({
  selector: 'app-candidate-cv',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './candidate-cv.component.html',
  styleUrl: './candidate-cv.component.scss'
})
export class CandidateCvComponent {
  private readonly service = inject(CvService);
  private readonly predictions = inject(PredictionService);
  private poll: ReturnType<typeof setInterval> | null = null;

  readonly acceptedTypes = ACCEPTED_TYPES;
  readonly flagText = FLAG_TEXT;
  readonly errorText = errorText;
  readonly tokenSegments = tokenSegments;
  readonly formatBytes = formatBytes;

  state = signal<CvConsentState | null>(null);
  documents = signal<CvSummary[]>([]);
  detail = signal<CvDetail | null>(null);
  language = signal<'vi' | 'en'>('vi');
  checked = signal<Set<string>>(new Set());
  uploading = signal(false);
  dragging = signal(false);
  error = signal<string | null>(null);
  message = signal<string | null>(null);

  form = computed(() => this.state()?.form ?? null);
  canUpload = computed(() => !!this.state()?.consentCurrent);
  allConfirmed = computed(() => {
    const form = this.form();
    return !!form && form.confirmations.every(c => this.checked().has(c.code));
  });
  blocks = computed(() => { const d = this.detail(); return d ? sectionBlocks(d.text, d.sections) : []; });

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stopPolling());
    this.load();
  }

  load(): void {
    this.service.consent().subscribe({
      next: state => {
        this.state.set(state);
        if (state.consentCurrent || state.consent) this.loadDocuments(); else this.documents.set([]);
      },
      error: () => this.error.set('Could not load your CV settings.')
    });
  }

  loadDocuments(): void {
    this.service.list().subscribe({
      next: documents => { this.documents.set(documents); this.ensurePolling(); },
      error: () => this.error.set('Could not load your CVs.')
    });
  }

  toggle(code: string, on: boolean): void {
    const next = new Set(this.checked());
    if (on) next.add(code); else next.delete(code);
    this.checked.set(next);
  }

  accept(): void {
    const form = this.form();
    if (!form || !this.allConfirmed()) return;
    this.clear();
    this.service.giveConsent(form.version, form.confirmations.map(c => c.code)).subscribe({
      next: () => { this.checked.set(new Set()); this.message.set('Thank you. You can now upload your CV.'); this.load(); },
      error: (error: HttpErrorResponse) => this.error.set(cvError(error, 'Could not record your consent.'))
    });
  }

  choose(input: HTMLInputElement): void {
    const file = input.files?.[0];
    input.value = '';
    if (file) this.upload(file);
  }

  dragOver(event: DragEvent): void {
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    this.dragging.set(!this.uploading());
  }

  dragLeave(event: DragEvent, zone: HTMLElement): void {
    if (!zone.contains(event.relatedTarget as Node | null)) this.dragging.set(false);
  }

  drop(event: DragEvent): void {
    const files = event.dataTransfer?.files;
    if (!files?.length) return;
    event.preventDefault();
    this.dragging.set(false);
    if (this.uploading()) return;
    if (files.length > 1) { this.clear(); this.error.set('Drop one file at a time.'); return; }
    this.upload(files[0]);
  }

  upload(file: File): void {
    this.clear();
    const problem = uploadProblem(file, this.state()?.maxUploadBytes ?? 10 * 1024 * 1024);
    if (problem) { this.error.set(problem); return; }
    this.uploading.set(true);
    this.service.upload(file).subscribe({
      next: () => {
        this.uploading.set(false);
        this.message.set(`${file.name} was uploaded. Identifying details are being removed.`);
        this.loadDocuments();
      },
      error: (error: HttpErrorResponse) => {
        this.uploading.set(false);
        this.error.set(cvError(error, 'The upload failed.'));
        if ((error.error as { error?: string } | null)?.error?.startsWith('consent')) this.load();
      }
    });
  }

  /** Refreshes the status of CVs still being processed or analysed; polling stops when none is left. */
  refreshPending(): void {
    const pending = this.documents().filter(d => this.inProgress(d));
    if (!pending.length) { this.stopPolling(); return; }
    for (const document of pending) {
      this.service.status(document.id).subscribe({
        next: status => {
          this.documents.update(list => list.map(d => d.id === status.id ? { ...d, ...status } : d));
          if (!IN_PROGRESS.includes(status.status) && this.detail()?.id === status.id) this.view(status.id);
        }
      });
    }
  }

  view(id: string): void {
    this.service.get(id).subscribe({
      next: detail => this.detail.set(detail),
      error: () => this.error.set('Could not open the CV.')
    });
  }

  remove(document: CvSummary): void {
    if (!confirm(`Delete ${document.fileName ?? 'this CV'}? The original file and its de-identified text are removed.`)) return;
    this.clear();
    this.service.delete(document.id).subscribe({
      next: () => {
        if (this.detail()?.id === document.id) this.detail.set(null);
        this.documents.update(list => list.filter(d => d.id !== document.id));
        this.message.set('The CV was deleted.');
      },
      error: () => this.error.set('Could not delete the CV.')
    });
  }

  withdraw(): void {
    if (!confirm('Withdraw your consent? All your CVs, their originals and their de-identified text will be deleted.')) return;
    this.clear();
    this.service.withdraw().subscribe({
      next: result => {
        this.detail.set(null);
        this.message.set(`Your consent was withdrawn and ${result.deletedDocuments} CV(s) were deleted.`);
        this.load();
      },
      error: () => this.error.set('Could not withdraw your consent.')
    });
  }

  analyze(document: CvSummary): void {
    this.clear();
    this.predictions.analyze(document.id).subscribe({
      next: () => { this.message.set('The CV was queued for analysis.'); this.loadDocuments(); },
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not request an analysis.'))
    });
  }

  isAnalysing(document: CvSummary): boolean {
    return ANALYSIS_IN_PROGRESS.includes(document.analysisStatus ?? '');
  }

  isBlocking(flag: string): boolean {
    return BLOCKING_FLAGS.includes(flag);
  }

  statusLabel(document: CvSummary): string {
    switch (document.status) {
      case 'Pending': return 'Waiting';
      case 'Processing': return 'Removing identifying details';
      case 'Ready': return 'Ready';
      case 'NeedsReview': return 'Needs manual review';
      default: return 'Could not be processed';
    }
  }

  private inProgress(document: CvSummary): boolean {
    return IN_PROGRESS.includes(document.status) || this.isAnalysing(document);
  }

  private ensurePolling(): void {
    if (this.poll || !this.documents().some(d => this.inProgress(d))) return;
    this.poll = setInterval(() => this.refreshPending(), 3000);
  }

  private stopPolling(): void {
    if (this.poll) clearInterval(this.poll);
    this.poll = null;
  }

  private clear(): void {
    this.error.set(null);
    this.message.set(null);
  }
}
