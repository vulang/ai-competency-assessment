import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector, inject } from '@angular/core';
import { HttpBackend, HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute } from '@angular/router';
import { of, throwError } from 'rxjs';
import { CvService } from '../src/app/core/cv/cv.service';
import { PredictionService } from '../src/app/core/cv/prediction.service';
import { evidenceSegments, outcomeLabel, predictionError } from '../src/app/core/cv/profile-display';
import { PredictionsAdminComponent } from '../src/app/features/admin/predictions/predictions-admin.component';
import { CvProfileComponent } from '../src/app/features/candidate/cv-profile/cv-profile.component';
import { ProfileEvidence, ProfileGroup } from '../src/app/models/prediction.model';
import { environment } from '../src/environments/environment';

const TEXT = '📧 Fine-tuned PhoBERT';
const evidence = (start: number, end: number): ProfileEvidence => ({ start, end, section: 'SKILLS', source: 'llm', indicator: null });

function group(code: string, status: ProfileGroup['status'], level: number | null, spans: ProfileEvidence[] = []): ProfileGroup {
  return { code, nameVi: `${code} vi`, nameEn: `${code} en`, status, level, evidence: spans, details: null,
    missingIndicators: status === 'SCORED' ? [] : [{ code: `${code}.1.1`, level: 1, textVi: 'x', textEn: 'y' }] };
}

const GROUPS = [group('DATA', 'NO_EVIDENCE', 0), group('FOUNDATION', 'SCORED', 2, [evidence(2, 12)]), group('TOOLS', 'NEEDS_REVIEW', null)];

test('evidence offsets count code points and level 0 is not a low score', () => {
  const segments = evidenceSegments(TEXT, [evidence(2, 12), evidence(7, 20)]);
  assert.deepEqual(segments.map(s => [s.text, s.evidence.length]), [['📧 ', 0], ['Fine-', 1], ['tuned', 2], [' PhoBERT', 1]]);
  assert.equal(evidenceSegments(TEXT, []).map(s => s.text).join(''), TEXT);
  assert.deepEqual(GROUPS.map(g => outcomeLabel(g, 'vi')), ['Không đủ bằng chứng', 'Trung cấp', 'Cần đánh giá bổ sung']);
  assert.match(predictionError({ error: { error: 'no_active_model' } }, 'x'), /not open yet/);
});

test('prediction service states a purpose and sends only chosen filters', () => {
  const injector = createEnvironmentInjector([provideHttpClientTesting(), { provide: HttpClient,
    useFactory: () => new HttpClient(inject(HttpBackend)) }], Injector.NULL as any);
  try {
    const service = runInInjectionContext(injector, () => new PredictionService());
    const http = injector.get(HttpTestingController);
    const base = `${environment.apiUrl}/api/admin/cv`;
    service.predictions('quality_review', { status: 'Done', tier: '', needsReview: 'true' }).subscribe();
    assert.equal(http.expectOne(r => r.url === `${base}/predictions`).request.params.toString(),
      'purpose=quality_review&status=Done&needsReview=true');
    service.saveFeedback('p1', 'DATA', 1, 'note').subscribe();
    const feedback = http.expectOne(`${base}/predictions/p1/feedback`).request;
    assert.deepEqual([feedback.method, feedback.body], ['PUT', { group: 'DATA', level: 1, note: 'note' }]);
    service.activateModel('cv-bundle-a').subscribe();
    assert.equal(http.expectOne(`${base}/models/cv-bundle-a/activate`).request.method, 'POST');
    service.profile('cv1').subscribe();
    http.expectOne(`${environment.apiUrl}/api/cv/cv1/profile`);
  } finally { injector.destroy(); }
});

test('the profile polls while queued, then opens the first group with evidence', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const states = ['Queued', 'Processing', 'Done'];
  let calls = 0;
  const injector = createEnvironmentInjector([
    { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['id', 'cv1']]) } } },
    { provide: CvService, useValue: { get: () => of({ text: TEXT }) } },
    { provide: PredictionService, useValue: { profile: () => {
      const status = states[calls++];
      return of({ status, groups: status === 'Done' ? GROUPS : [] });
    } } }
  ], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new CvProfileComponent());
    assert.ok(component.pending());
    t.mock.timers.tick(3000);
    t.mock.timers.tick(3000);
    assert.equal(component.profile()!.status, 'Done');
    t.mock.timers.tick(60000);
    assert.equal(calls, 3);
    assert.equal(component.selected()!.code, 'FOUNDATION');
    assert.equal(component.quote(component.selected()!.evidence[0]), 'Fine-tuned');
    assert.deepEqual(component.suggestions().map(g => g.code), ['DATA', 'TOOLS']);
  } finally { injector.destroy(); }
});

test('staff correct a group, and registry problems are shown', () => {
  const saved: unknown[][] = [];
  const staffGroups = GROUPS.map(g => ({ ...g, details: { predictedLevel: g.level ?? 1, confidence: 0.4, abstainReasons: [],
    thresholdProbabilities: null } }));
  const injector = createEnvironmentInjector([{ provide: PredictionService, useValue: {
    summary: () => of(null), models: () => of([]), predictions: () => of([]),
    prediction: () => of({ id: 'p1', groups: staffGroups, feedback: [] }),
    saveFeedback: (...args: unknown[]) => { saved.push(args); return args[2] === 3
      ? throwError(() => ({ error: { error: 'prediction_not_done' } }))
      : of({ group: args[1], level: args[2], note: args[3], updatedAt: '' }); },
    syncModels: () => of({ registered: ['cv-bundle-b'], changed: ['cv-bundle-a'], invalid: [] })
  } }], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new PredictionsAdminComponent());
    component.loadPredictions();
    assert.match(component.error()!, /purpose/);
    component.purpose.set('quality_review');
    component.open({ id: 'p1' });
    assert.equal(component.selectedCode(), 'TOOLS'); // the group that needs review comes first
    assert.equal(component.draftLevel(), 1);
    component.draftLevel.set(0);
    component.draftNote.set('Tool list only');
    component.saveFeedback();
    assert.deepEqual(saved[0], ['p1', 'TOOLS', 0, 'Tool list only']);
    assert.equal(component.feedbackFor('TOOLS')!.level, 0);
    component.draftLevel.set(3);
    component.saveFeedback();
    assert.match(component.error()!, /finished/);
    component.sync();
    assert.match(component.message()!, /cv-bundle-b/);
    assert.match(component.error()!, /cv-bundle-a was changed/);
  } finally { injector.destroy(); }
});
