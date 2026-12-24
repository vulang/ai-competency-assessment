import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector, inject } from '@angular/core';
import { HttpBackend, HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { of } from 'rxjs';
import { INTEGRATION_TEXT, caseRows, cvOutcome, stateLabel, testOutcome } from '../src/app/core/integration/integration-display';
import { IntegrationService } from '../src/app/core/integration/integration.service';
import { IntegrationAdminComponent } from '../src/app/features/admin/integration/integration-admin.component';
import { ComparedLevels, IntegrationCase, IntegrationStatistics } from '../src/app/models/integration.model';
import { environment } from '../src/environments/environment';

const levels = (cvLevel: number | null, testLevel: 1 | 2 | 3 | null, state: ComparedLevels['state']): ComparedLevels => ({
  cvStatus: cvLevel === null ? 'NEEDS_REVIEW' : cvLevel ? 'SCORED' : 'NO_EVIDENCE', cvLevel, testLevel, testPercent: 60, state, recommendation: null
});

const CASES: IntegrationCase[] = [
  { pseudoId: 'a', cvPredictionId: 'p1', rulesVersion: 'int-v1', groups: [
    { group: 'DATA', ...levels(1, 2, 'CONSISTENT') }, { group: 'TOOLS', ...levels(null, 3, null) }] },
  { pseudoId: 'b', cvPredictionId: 'p2', rulesVersion: 'int-v1', groups: [
    { group: 'DATA', ...levels(3, 1, 'CV_HIGHER') }, { group: 'TOOLS', ...levels(0, 3, 'CV_NO_EVIDENCE') }] }
];

test('missing evidence, uncertainty and unmeasured groups are named, not scored', () => {
  assert.equal(cvOutcome(levels(0, 2, 'CV_NO_EVIDENCE'), 'vi'), 'Không đủ bằng chứng');
  assert.equal(cvOutcome(levels(null, 2, null), 'vi'), 'Cần đánh giá bổ sung');
  assert.equal(testOutcome(levels(1, null, null), 'vi'), 'Chưa có mức');
  assert.equal(testOutcome(levels(1, 3, 'TEST_HIGHER'), 'en'), 'Advanced');
  assert.equal(stateLabel(null, 'vi'), 'Chưa so sánh được');
  assert.deepEqual(Object.keys(INTEGRATION_TEXT.vi.states), Object.keys(INTEGRATION_TEXT.en.states));
});

test('cases list the largest differences first and leave out groups that were not compared', () => {
  assert.deepEqual(caseRows(CASES, '', '').map(r => `${r.pseudoId} ${r.group}`), ['b TOOLS', 'b DATA', 'a DATA']);
  assert.deepEqual(caseRows(CASES, 'CV_HIGHER', '').map(r => r.pseudoId), ['b']);
  assert.deepEqual(caseRows(CASES, '', 'TOOLS').map(r => r.pseudoId), ['b']);
});

test('integration service states a purpose for cases', () => {
  const injector = createEnvironmentInjector([provideHttpClientTesting(), { provide: HttpClient,
    useFactory: () => new HttpClient(inject(HttpBackend)) }], Injector.NULL as any);
  try {
    const service = runInInjectionContext(injector, () => new IntegrationService());
    const http = injector.get(HttpTestingController);
    service.report().subscribe();
    http.expectOne(`${environment.apiUrl}/api/integration/report`);
    service.cases('research_analysis').subscribe();
    assert.equal(http.expectOne(r => r.url === `${environment.apiUrl}/api/admin/integration/cases`).request.params.toString(), 'purpose=research_analysis');
    service.export().subscribe();
    assert.equal(http.expectOne(`${environment.apiUrl}/api/admin/integration/export`).request.responseType, 'blob');
  } finally { injector.destroy(); }
});

test('the cohort page shows a matrix per group and asks for a purpose', () => {
  const row = (group: string | null, compared: number, matrix: number[][]): IntegrationStatistics => ({ group, compared, notCompared: 0,
    bothLevels: compared, spearman: null, pearson: null, exactAgreement: null, agreementWithinOne: null,
    states: { CONSISTENT: compared, CV_HIGHER: 0, TEST_HIGHER: 0, CV_NO_EVIDENCE: 0 }, matrix });
  const purposes: string[] = [];
  const injector = createEnvironmentInjector([{ provide: IntegrationService, useValue: {
    summary: () => of({ rulesVersion: 'int-v1', maxConsistentDifference: 1, participants: 2, total: row(null, 2, [[2]]), groups: [row('DATA', 0, [[1]])] }),
    cases: (purpose: string) => { purposes.push(purpose); return of(CASES); }
  } }], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new IntegrationAdminComponent());
    assert.deepEqual(component.rows().map(r => component.name(r.group)), ['Data', 'All groups']);
    assert.deepEqual(component.rows().map(r => component.share(r, 'CONSISTENT')), [null, 1]);
    assert.deepEqual(component.matrix(), [[2]]);
    component.matrixGroup.set('DATA');
    assert.deepEqual(component.matrix(), [[1]]);
    component.loadCases();
    assert.match(component.error()!, /purpose/);
    component.purpose.set('research_analysis');
    component.loadCases();
    assert.deepEqual([purposes, component.error(), component.shownCases().length], [['research_analysis'], null, 3]);
  } finally { injector.destroy(); }
});
