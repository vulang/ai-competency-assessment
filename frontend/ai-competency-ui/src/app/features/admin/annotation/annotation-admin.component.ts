import { Component, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { AnnotationService } from '../../../core/cv/annotation.service';
import {
  LEVELS, REASON_TEXT, STATE_TEXT, annotationError, markSegments, parseDocumentIds, parseEvaluationReport, trimRange
} from '../../../core/cv/annotation-display';
import { codePointOffset, sliceText } from '../../../core/cv/text-offsets';
import { STAFF_PURPOSES } from '../../../core/cv/cv-display';
import { saveBlob } from '../../../shared/download';
import {
  AnnotationDocument, AnnotationGroup, AnnotationRow, AnnotationSpan, AnnotationSummary, AnnotatorLabel, PiiVerification
} from '../../../models/annotation.model';

type Tab = 'overview' | 'queue';

/**
 * CV annotation (Phase 4, thesis §2.3, §2.4.2): two LLM annotators label each CV; a person decides the
 * groups they disagree on and confirms every group of test-set CVs. Spans are chosen by selecting
 * text, so offsets always refer to the stored de-identified text.
 */
@Component({
  selector: 'app-annotation-admin',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './annotation-admin.component.html',
  styles: [`
    .cv-text { white-space: pre-wrap; font-family: inherit; font-size: .9rem; max-height: 70vh; overflow: auto; }
    .mark-a { border-bottom: 2px solid #0d6efd; }
    .mark-b { box-shadow: inset 0 -5px 0 rgba(253, 126, 20, .45); }
    .mark-draft { background: rgba(25, 135, 84, .25); }
    .group-row.active { outline: 2px solid #0d6efd; }
  `]
})
export class AnnotationAdminComponent {
  private readonly service = inject(AnnotationService);

  readonly purposes = STAFF_PURPOSES;
  readonly levels = LEVELS;
  readonly stateText = STATE_TEXT;
  readonly reasonText = REASON_TEXT;
  readonly states = Object.keys(STATE_TEXT);

  tab = signal<Tab>('overview');
  summary = signal<AnnotationSummary | null>(null);
  verifications = signal<PiiVerification[]>([]);
  purpose = signal('annotation');
  stateFilter = signal('needs_adjudication');
  sourceFilter = signal('');
  rows = signal<AnnotationRow[] | null>(null);
  detail = signal<AnnotationDocument | null>(null);
  error = signal<string | null>(null);
  message = signal<string | null>(null);

  runSources = signal<string[]>(['A']);
  rerun = signal(false);
  piiVersion = signal('pp-v1');
  piiReport = signal('');
  piiNotes = signal('');
  reviewIds = signal('');

  /** The group being decided and the draft decision. */
  editing = signal<string | null>(null);
  draftLevel = signal(0);
  draftSpans = signal<AnnotationSpan[]>([]);
  draftReason = signal('disagreement');
  draftNote = signal('');
  draftIndicator = signal('');
  selection = signal<{ start: number; end: number } | null>(null);

  editingGroup = computed(() => this.detail()?.groups.find(g => g.code === this.editing()) ?? null);
  segments = computed(() => {
    const d = this.detail();
    const group = this.editing();
    if (!d) return [];
    const spans = (label: AnnotatorLabel | undefined) => label?.spans ?? [];
    return markSegments(d.text, spans(this.label(d, 'a', group)), spans(this.label(d, 'b', group)), group ? this.draftSpans() : []);
  });

  constructor() {
    this.refresh();
  }

  show(tab: Tab): void {
    this.tab.set(tab);
    if (tab === 'queue' && this.rows() === null) this.loadQueue();
  }

  refresh(): void {
    this.service.summary().subscribe({
      next: summary => this.summary.set(summary),
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not load the annotation summary.'))
    });
    this.service.piiVerifications().subscribe({ next: list => this.verifications.set(list) });
  }

  toggleSource(source: string, on: boolean): void {
    this.runSources.update(list => on ? [...new Set([...list, source])] : list.filter(s => s !== source));
  }

  run(): void {
    if (!this.runSources().length) return;
    this.clear();
    this.service.run(this.runSources(), this.rerun()).subscribe({
      next: r => {
        this.message.set(`Queued ${r.queued} CVs for both annotators; ${r.alreadyAnnotated} already annotated, ` +
          `${r.awaitingPiiVerification} waiting for PII verification, ${r.notEligible} not ready.`);
        this.refresh();
      },
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not start the annotators.'))
    });
  }

  recordVerification(): void {
    this.clear();
    const report = parseEvaluationReport(this.piiReport());
    if (!report) { this.error.set('Paste the JSON printed by research/evaluate.py (or its --report file).'); return; }
    this.service.recordPiiVerification(this.piiVersion().trim(), report.documents, report.byType, this.piiNotes()).subscribe({
      next: r => {
        this.message.set(r.passed
          ? `PII recall passed for ${this.piiVersion()}: real CVs of this version can be annotated.`
          : `Recorded, but not passed${r.tooFewDocuments ? ': too few CVs' : ''}${r.failing.length ? `; below target: ${r.failing.join(', ')}` : ''}.`);
        this.piiReport.set('');
        this.refresh();
      },
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not record the verification.'))
    });
  }

  requestReview(): void {
    const ids = parseDocumentIds(this.reviewIds());
    if (!ids.length) { this.error.set('Paste review-request.json from the split builder, or a list of CV IDs.'); return; }
    this.clear();
    this.service.requestReview(ids).subscribe({
      next: r => { this.message.set(`${r.added} CVs added to test-set review (${r.alreadyRequested} already, ${r.unknown} unknown).`); this.reviewIds.set(''); this.refresh(); },
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not request the review.'))
    });
  }

  exportDataset(): void {
    this.clear();
    this.service.export('ABCD').subscribe({
      next: blob => saveBlob(blob, `cv-dataset-${new Date().toISOString().slice(0, 10)}.jsonl`),
      error: () => this.error.set('Could not export the dataset.')
    });
  }

  loadQueue(): void {
    this.clear();
    this.reloadRows();
  }

  private reloadRows(): void {
    this.service.documents(this.purpose(), this.stateFilter() || null, this.sourceFilter() || null).subscribe({
      next: rows => this.rows.set(rows),
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not load the queue.'))
    });
  }

  open(row: { id: string }, keepGroup = false): void {
    this.service.document(row.id, this.purpose()).subscribe({
      next: detail => {
        this.detail.set(detail);
        if (!keepGroup) {
          const first = detail.groups.find(g => g.resolution.pending || (detail.reviewRequested && g.resolution.resolution !== 'adjudicated'));
          if (first) this.edit(first); else this.editing.set(null);
        }
      },
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not open the CV.'))
    });
  }

  label(document: AnnotationDocument, annotator: 'a' | 'b', group: string | null): AnnotatorLabel | undefined {
    return group ? document.annotations[annotator]?.labels.find(l => l.group === group) : undefined;
  }

  /** Starts a decision from the current resolution, or from both annotators' spans when it is pending. */
  edit(group: AnnotationGroup): void {
    const d = this.detail()!;
    const resolution = group.resolution;
    const pooled = [...(this.label(d, 'a', group.code)?.spans ?? []), ...(this.label(d, 'b', group.code)?.spans ?? [])];
    const spans = resolution.pending ? pooled : resolution.spans;
    this.editing.set(group.code);
    this.draftLevel.set(resolution.level ?? Math.min(...[this.label(d, 'a', group.code)?.level, this.label(d, 'b', group.code)?.level]
      .filter((l): l is number => l != null), 3));
    this.draftSpans.set(spans.filter((s, i) => spans.findIndex(x => x.start === s.start && x.end === s.end && x.indicator === s.indicator) === i));
    this.draftReason.set(group.adjudication?.reason ?? (d.reviewRequested && !resolution.pending ? 'test_review' : 'disagreement'));
    this.draftNote.set(group.adjudication?.note ?? '');
    this.draftIndicator.set(group.indicators[0]?.code ?? '');
    this.selection.set(null);
  }

  /** Records the text the person selected in the CV, as offsets into the stored text. */
  captureSelection(): void {
    const selection = globalThis.getSelection?.();
    const d = this.detail();
    if (!selection || selection.rangeCount === 0 || selection.isCollapsed || !d) return;
    const offset = (node: Node | null, within: number) => {
      const element = node?.nodeType === 3 ? node.parentElement : node as HTMLElement | null;
      const start = element?.closest?.('[data-start]')?.getAttribute('data-start');
      return start == null ? null : Number(start) + (node?.nodeType === 3 ? codePointOffset(node.textContent ?? '', within) : 0);
    };
    const range = selection.getRangeAt(0);
    const start = offset(range.startContainer, range.startOffset);
    const end = offset(range.endContainer, range.endOffset);
    if (start == null || end == null) return;
    this.selection.set(trimRange(d.text, start, end));
  }

  addSelection(): void {
    const range = this.selection();
    if (!range || !this.draftIndicator()) return;
    this.draftSpans.update(spans => [...spans, { ...range, indicator: this.draftIndicator() }].sort((x, y) => x.start - y.start));
    this.selection.set(null);
    globalThis.getSelection?.()?.removeAllRanges();
  }

  removeSpan(index: number): void {
    this.draftSpans.update(spans => spans.filter((_, i) => i !== index));
  }

  setSpanIndicator(index: number, indicator: string): void {
    this.draftSpans.update(spans => spans.map((s, i) => i === index ? { ...s, indicator } : s));
  }

  /** Saves the decision; the API refuses a level 1–3 without evidence. */
  save(): void {
    const d = this.detail();
    const group = this.editing();
    if (!d || !group) return;
    if (this.draftLevel() > 0 && !this.draftSpans().length) { this.error.set('A level 1–3 needs at least one evidence span (thesis §2.3).'); return; }
    this.clear();
    const spans = this.draftLevel() === 0 ? [] : this.draftSpans().map(s => ({ start: s.start, end: s.end, indicator: s.indicator }));
    this.service.adjudicate(d.id, group, { level: this.draftLevel(), spans, reason: this.draftReason(), note: this.draftNote() }).subscribe({
      next: () => { this.message.set(`Saved ${group} = ${this.draftLevel()}.`); this.afterChange(d, group); },
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not save the decision.'))
    });
  }

  removeDecision(): void {
    const d = this.detail();
    const group = this.editing();
    if (!d || !group) return;
    this.clear();
    this.service.removeAdjudication(d.id, group).subscribe({
      next: () => { this.message.set(`Removed the decision for ${group}; the annotators' labels apply again.`); this.afterChange(d, group); },
      error: (error: HttpErrorResponse) => this.error.set(annotationError(error, 'Could not remove the decision.'))
    });
  }

  quote(span: AnnotationSpan): string {
    const text = sliceText(this.detail()?.text ?? '', span.start, span.end);
    return text.length > 140 ? `${text.slice(0, 137)}…` : text;
  }

  entries(record: Record<string, number> | null | undefined): [string, number][] {
    return Object.entries(record ?? {});
  }

  private afterChange(document: AnnotationDocument, group: string): void {
    this.service.document(document.id, this.purpose()).subscribe({
      next: detail => {
        this.detail.set(detail);
        const next = detail.groups.find(g => g.code !== group &&
          (g.resolution.pending || (detail.reviewRequested && g.resolution.resolution !== 'adjudicated')));
        const current = detail.groups.find(g => g.code === group)!;
        this.edit(next ?? current);
        if (this.rows()) this.reloadRows();
      }
    });
  }

  private clear(): void {
    this.error.set(null);
    this.message.set(null);
  }
}
