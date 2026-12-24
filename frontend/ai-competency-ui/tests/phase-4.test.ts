import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector, inject } from '@angular/core';
import { HttpBackend, HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { of, throwError } from 'rxjs';
import { AnnotationService } from '../src/app/core/cv/annotation.service';
import {
  annotationError, markSegments, parseDocumentIds, parseEvaluationReport, trimRange
} from '../src/app/core/cv/annotation-display';
import { AnnotationAdminComponent } from '../src/app/features/admin/annotation/annotation-admin.component';
import { AnnotationDocument, AnnotationGroup } from '../src/app/models/annotation.model';
import { environment } from '../src/environments/environment';

const TEXT = 'KINH NGHIỆM\nXây dựng mô hình phân loại bằng PhoBERT, đạt F1 0.91.';

function group(code: string, resolution: AnnotationGroup['resolution']): AnnotationGroup {
  return { code, nameVi: code, nameEn: code, resolution, adjudication: null,
    indicators: [{ code: `${code}.1.1`, level: 1, textVi: 'x', textEn: 'x' }, { code: `${code}.2.1`, level: 2, textVi: 'y', textEn: 'y' }] };
}

function documentFixture(): AnnotationDocument {
  const evidence = { start: 12, end: 47, section: 'EXPERIENCE', indicator: 'DATA.2.1' };
  return {
    id: 'doc-1', pseudoId: 'pseudo-1', source: 'A', isSynthetic: false, status: 'Ready', preprocessingVersion: 'pp-v1',
    frameworkVersion: 'cv-v1', guidelineVersion: 'cv-guide-v1', text: TEXT, sections: null, qualityFlags: [],
    state: 'needs_adjudication', reviewRequested: false, humanReviewed: false,
    groups: [
      group('APPLICATION', { group: 'APPLICATION', level: 2, spans: [evidence], resolution: 'agreed', needsAdjudication: null, pending: false }),
      group('DATA', { group: 'DATA', level: null, spans: [], resolution: 'pending', needsAdjudication: 'level_gap', pending: true })
    ],
    annotations: {
      a: { annotatorId: 'llm:A', model: 'm-a', promptVersion: 'rubric-v1', temperature: 0, createdAt: '', labels: [
        { group: 'DATA', level: 1, spans: [evidence], rationale: 'r', issues: [] }] },
      b: { annotatorId: 'llm:B', model: 'm-b', promptVersion: 'evidence-v1', temperature: 0, createdAt: '', labels: [
        { group: 'DATA', level: 3, spans: [{ ...evidence, indicator: 'DATA.3.1' }], rationale: 'r', issues: [] }] }
    }
  };
}

test('annotation helpers mark spans, trim selections and read research outputs', () => {
  const segments = markSegments('abcdefghij', [{ start: 2, end: 6, indicator: null }], [{ start: 4, end: 8, indicator: null }], []);
  assert.deepEqual(segments.map(s => [s.text, s.a, s.b]), [['ab', false, false], ['cd', true, false], ['ef', true, true],
    ['gh', false, true], ['ij', false, false]]);
  assert.equal(segments.map(s => s.text).join(''), 'abcdefghij');
  assert.deepEqual(trimRange('  word  ', 0, 8), { start: 2, end: 6 });
  assert.equal(trimRange('   ', 0, 3), null);

  // Offsets count characters as the analyzer does: an emoji is one, although JavaScript counts two.
  assert.deepEqual(markSegments('📧 ab', [{ start: 2, end: 4, indicator: null }], [], []).map(s => [s.start, s.text, s.a]),
    [[0, '📧 ', false], [2, 'ab', true]]);
  assert.deepEqual(trimRange('📧 ab ', 1, 5), { start: 2, end: 4 });

  const report = JSON.stringify({ documents: 31, pii: { by_type: { NAME: { total: 40, removed: 40, recall: 1 } } },
    leaks: [{ value: 'Nguyễn Văn An' }] });
  assert.deepEqual(parseEvaluationReport(report), { documents: 31, byType: { NAME: { total: 40, removed: 40, recall: 1 } } });
  assert.equal(parseEvaluationReport('{"documents": 3}'), null);
  const id = '3f2b1c4d-1111-4222-8333-944455556666';
  assert.deepEqual(parseDocumentIds(JSON.stringify({ documentIds: [id], reason: 'test_split' })), [id]);
  assert.deepEqual(parseDocumentIds(`ids: ${id}, junk`), [id]);
  assert.match(annotationError({ error: { error: 'span_required' } }, 'x'), /evidence span/);
  assert.match(annotationError({ error: { error: 'indicator_at_level_required' } }, 'x'), /at the chosen level/);
});

test('annotation service calls the annotation API with purposes', () => {
  const injector = createEnvironmentInjector([provideHttpClientTesting(), { provide: HttpClient,
    useFactory: () => new HttpClient(inject(HttpBackend)) }], Injector.NULL as any);
  try {
    const service = runInInjectionContext(injector, () => new AnnotationService());
    const http = injector.get(HttpTestingController);
    const base = `${environment.apiUrl}/api/admin/annotation`;
    service.run(['A', 'D'], false).subscribe();
    const run = http.expectOne(`${base}/runs`);
    assert.deepEqual(run.request.body, { sources: ['A', 'D'], rerun: false, documentIds: undefined });
    service.documents('annotation', 'needs_review', null).subscribe();
    assert.equal(http.expectOne(r => r.url === `${base}/documents`).request.params.get('state'), 'needs_review');
    service.adjudicate('doc-1', 'DATA', { level: 0, spans: [], reason: 'disagreement', note: '' }).subscribe();
    assert.equal(http.expectOne(`${base}/documents/doc-1/groups/DATA`).request.method, 'PUT');
    service.export('ABCD').subscribe();
    const exported = http.expectOne(r => r.url === `${base}/export`);
    assert.equal(exported.request.params.get('purpose'), 'research_analysis');
    assert.equal(exported.request.responseType, 'blob');
  } finally { injector.destroy(); }
});

test('adjudication starts from both annotators, needs evidence for levels 1–3 and moves to the next group', () => {
  const saved: unknown[][] = [];
  const verified: unknown[][] = [];
  let detail = documentFixture();
  const injector = createEnvironmentInjector([{ provide: AnnotationService, useValue: {
    summary: () => of(null),
    piiVerifications: () => of([]),
    documents: () => of([]),
    document: () => of(detail),
    adjudicate: (...args: unknown[]) => { saved.push(args); return args[2] && (args[2] as { level: number }).level === 3
      ? throwError(() => ({ error: { error: 'invalid_indicator' } })) : of({}); },
    recordPiiVerification: (...args: unknown[]) => { verified.push(args); return of({ passed: true, failing: [], tooFewDocuments: false }); }
  } }], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new AnnotationAdminComponent());
    component.open({ id: 'doc-1' });
    assert.equal(component.editing(), 'DATA'); // the first group needing a decision
    assert.equal(component.draftLevel(), 1); // the lower of the two levels as a starting point
    assert.equal(component.draftSpans().length, 2); // both annotators' evidence, same passage, different indicators
    assert.ok(component.segments().some(s => s.a && s.b && s.draft));

    component.draftSpans.set([]);
    component.draftLevel.set(2);
    component.save();
    assert.equal(saved.length, 0);
    assert.match(component.error()!, /evidence span/);

    component.selection.set({ start: 12, end: 30 });
    component.draftIndicator.set('DATA.2.1');
    component.addSelection();
    detail = { ...detail, state: 'complete' };
    component.save();
    assert.deepEqual(saved[0], ['doc-1', 'DATA', { level: 2, spans: [{ start: 12, end: 30, indicator: 'DATA.2.1' }],
      reason: 'disagreement', note: '' }]);
    assert.match(component.message()!, /DATA = 2/);

    component.draftLevel.set(3);
    component.save();
    assert.match(component.error()!, /indicator/);

    // Selecting "PhoBERT" after an emoji gives offsets that count the emoji once.
    detail = { ...detail, text: '📧 PhoBERT' };
    component.detail.set(detail);
    const span = { nodeType: 1, closest: () => ({ getAttribute: () => '0' }) };
    const node = { nodeType: 3, textContent: '📧 PhoBERT', parentElement: span };
    const getSelection = globalThis.getSelection;
    globalThis.getSelection = (() => ({ rangeCount: 1, isCollapsed: false, removeAllRanges: () => {},
      getRangeAt: () => ({ startContainer: node, startOffset: 3, endContainer: node, endOffset: 10 }) })) as any;
    try { component.captureSelection(); } finally { globalThis.getSelection = getSelection; }
    assert.deepEqual(component.selection(), { start: 2, end: 9 });
    assert.equal(component.quote({ start: 2, end: 9, indicator: null }), 'PhoBERT');

    component.piiReport.set('not json');
    component.recordVerification();
    assert.equal(verified.length, 0);
    component.piiReport.set(JSON.stringify({ documents: 30, pii: { by_type: { EMAIL: { total: 3, removed: 3, recall: 1 } } } }));
    component.recordVerification();
    assert.equal(verified[0][1], 30);
    assert.match(component.message()!, /passed/);
  } finally { injector.destroy(); }
});
