import { Component, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { HttpErrorResponse } from '@angular/common/http';
import { CvService } from '../../../core/cv/cv.service';
import { PredictionService } from '../../../core/cv/prediction.service';
import { predictionError } from '../../../core/cv/profile-display';
import {
  BLOCKING_FLAGS, FLAG_TEXT, STAFF_PURPOSES, cvError, errorText, sectionBlocks, tokenSegments
} from '../../../core/cv/cv-display';
import { CvAdminDetail, CvAdminDocument, CvAdminSummary, CvAuditEntry, CvConsentForm } from '../../../models/cv.model';

type Tab = 'documents' | 'consent' | 'audit';

/**
 * Staff view of CV intake (thesis §2.4.3, §2.5): de-identified documents, quality flags, the audit
 * trail and consent forms. Reading CV content requires a stated purpose, which the API records.
 */
@Component({
  selector: 'app-cv-admin',
  standalone: true,
  imports: [CommonModule, ReactiveFormsModule],
  templateUrl: './cv-admin.component.html'
})
export class CvAdminComponent {
  private readonly service = inject(CvService);
  private readonly predictions = inject(PredictionService);
  private readonly fb = inject(FormBuilder);

  readonly purposes = STAFF_PURPOSES;
  readonly flagText = FLAG_TEXT;
  readonly errorText = errorText;
  readonly tokenSegments = tokenSegments;
  readonly statuses = ['Pending', 'Processing', 'Ready', 'NeedsReview', 'Failed'];

  tab = signal<Tab>('documents');
  purpose = signal('');
  statusFilter = signal('');
  summary = signal<CvAdminSummary | null>(null);
  documents = signal<CvAdminDocument[] | null>(null);
  detail = signal<CvAdminDetail | null>(null);
  audit = signal<CvAuditEntry[]>([]);
  forms = signal<CvConsentForm[]>([]);
  selectedForm = signal<CvConsentForm | null>(null);
  creating = signal(false);
  formLanguage = signal<'vi' | 'en'>('vi');
  error = signal<string | null>(null);
  message = signal<string | null>(null);

  blocks = computed(() => { const d = this.detail(); return d ? sectionBlocks(d.text, d.sections) : []; });
  activeForm = computed(() => this.forms().find(f => f.isActive) ?? null);

  consentForm = this.fb.nonNullable.group({
    version: ['', [Validators.required, Validators.pattern(/^[a-z0-9][a-z0-9._-]{2,63}$/)]],
    title: ['', [Validators.required, Validators.maxLength(256)]],
    bodyVi: ['', Validators.required],
    bodyEn: ['', Validators.required],
    retentionMonths: [24, [Validators.required, Validators.min(1), Validators.max(120)]]
  });

  approvalForm = this.fb.nonNullable.group({
    approvedBy: ['', [Validators.required, Validators.maxLength(256)]],
    approvalNotes: ['']
  });

  constructor() {
    this.loadSummary();
    this.loadForms();
  }

  show(tab: Tab): void {
    this.tab.set(tab);
    if (tab === 'audit') this.loadAudit(null);
  }

  loadSummary(): void {
    this.service.summary().subscribe({ next: summary => this.summary.set(summary) });
  }

  loadDocuments(): void {
    if (!this.purpose()) { this.error.set(errorText('purpose_required')); return; }
    this.clear();
    this.service.documents(this.purpose(), this.statusFilter() || null).subscribe({
      next: documents => this.documents.set(documents),
      error: (error: HttpErrorResponse) => this.error.set(cvError(error, 'Could not load CVs.'))
    });
  }

  open(document: CvAdminDocument): void {
    if (!this.purpose()) { this.error.set(errorText('purpose_required')); return; }
    this.service.document(document.id, this.purpose()).subscribe({
      next: detail => this.detail.set(detail),
      error: (error: HttpErrorResponse) => this.error.set(cvError(error, 'Could not open the CV.'))
    });
  }

  reprocess(document: CvAdminDocument): void {
    this.clear();
    this.service.reprocess(document.id).subscribe({
      next: () => { this.message.set('The CV was queued for preprocessing.'); this.loadDocuments(); this.loadSummary(); },
      error: (error: HttpErrorResponse) => this.error.set(cvError(error, 'Could not queue the CV.'))
    });
  }

  analyze(document: CvAdminDocument): void {
    this.clear();
    this.predictions.requestAnalysis(document.id).subscribe({
      next: () => this.message.set('The CV was queued for analysis. See CV analysis for the result.'),
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not queue the analysis.'))
    });
  }

  loadAudit(documentId: string | null): void {
    this.service.audit(documentId).subscribe({
      next: entries => this.audit.set(entries),
      error: () => this.error.set('Could not load the audit log.')
    });
  }

  showAudit(documentId: string): void {
    this.tab.set('audit');
    this.loadAudit(documentId);
  }

  loadForms(select?: string): void {
    this.service.consentForms().subscribe({
      next: forms => {
        this.forms.set(forms);
        const chosen = forms.find(f => f.version === select) ?? forms.find(f => f.isActive) ?? forms[0] ?? null;
        if (chosen) this.selectForm(chosen);
      },
      error: () => this.error.set('Could not load consent forms.')
    });
  }

  selectForm(form: CvConsentForm): void {
    this.creating.set(false);
    this.selectedForm.set(form);
    this.consentForm.reset({
      version: form.version, title: form.title, retentionMonths: form.retentionMonths, bodyVi: form.bodyVi, bodyEn: form.bodyEn
    });
    if (form.status === 'Draft') this.consentForm.enable(); else this.consentForm.disable();
    this.consentForm.controls.version.disable();
  }

  /** Starts a new draft from the selected form's text. */
  startNew(): void {
    const base = this.selectedForm() ?? this.activeForm();
    this.creating.set(true);
    this.selectedForm.set(null);
    this.consentForm.enable();
    this.consentForm.reset({
      version: '', title: base?.title ?? '', retentionMonths: base?.retentionMonths ?? 24,
      bodyVi: base?.bodyVi ?? '', bodyEn: base?.bodyEn ?? ''
    });
  }

  saveForm(): void {
    if (this.consentForm.invalid) { this.consentForm.markAllAsTouched(); return; }
    this.clear();
    const value = this.consentForm.getRawValue();
    const request = this.creating()
      ? this.service.createConsentForm(value)
      : this.service.updateConsentForm(this.selectedForm()!.version, value);
    request.subscribe({
      next: form => { this.message.set(`Saved ${form.version}.`); this.loadForms(form.version); },
      error: (error: HttpErrorResponse) => this.error.set(cvError(error, 'Could not save the consent form.'))
    });
  }

  publishForm(): void {
    const form = this.selectedForm();
    if (!form || this.approvalForm.invalid) { this.approvalForm.markAllAsTouched(); return; }
    if (!confirm(`Publish ${form.version}? It becomes immutable, and participants must consent to it before their next upload.`)) return;
    this.clear();
    const { approvedBy, approvalNotes } = this.approvalForm.getRawValue();
    this.service.publishConsentForm(form.version, approvedBy, approvalNotes).subscribe({
      next: published => {
        this.message.set(`Published ${published.version}. CV uploads are open under this form.`);
        this.approvalForm.reset();
        this.loadForms(published.version);
      },
      error: (error: HttpErrorResponse) => this.error.set(cvError(error, 'Could not publish the consent form.'))
    });
  }

  placeholders(form: CvConsentForm | null): boolean {
    return !!form && [form.bodyVi, form.bodyEn, form.title].some(t => t.includes('[Cần điền') || t.includes('[To fill'));
  }

  entries(record: Record<string, number> | null | undefined): [string, number][] {
    return Object.entries(record ?? {});
  }

  isBlocking(flag: string): boolean {
    return BLOCKING_FLAGS.includes(flag);
  }

  private clear(): void {
    this.error.set(null);
    this.message.set(null);
  }
}
