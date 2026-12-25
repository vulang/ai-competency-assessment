import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector, inject } from '@angular/core';
import { HttpBackend, HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Observable, of, throwError } from 'rxjs';
import { USABILITY_TEXT } from '../src/app/core/usability/usability-text';
import { UsabilityService } from '../src/app/core/usability/usability.service';
import { UsabilitySurveyComponent } from '../src/app/features/candidate/usability/usability-survey.component';
import { UsabilityAnswers, UsabilityState } from '../src/app/models/usability.model';
import { environment } from '../src/environments/environment';

function survey(state: UsabilityState, save: (answers: UsabilityAnswers) => Observable<void> = () => of(undefined)) {
  const injector = createEnvironmentInjector([{ provide: UsabilityService, useValue: {
    mine: () => of(state), save, remove: () => of(undefined)
  } }], Injector.NULL as any);
  const component = runInInjectionContext(injector, () => new UsabilitySurveyComponent());
  return { component, injector };
}

test('both languages have the ten statements and the same texts', () => {
  assert.equal(USABILITY_TEXT.vi.items.length, 10);
  assert.equal(USABILITY_TEXT.en.items.length, 10);
  assert.deepEqual(Object.keys(USABILITY_TEXT.vi), Object.keys(USABILITY_TEXT.en));
});

test('the survey is sent only when every statement is answered', () => {
  const sent: UsabilityAnswers[] = [];
  const { component, injector } = survey({ eligible: true, response: null }, answers => { sent.push(answers); return of(undefined); });
  try {
    for (let i = 0; i < 9; i++) component.answer(i, 4);
    component.save();
    assert.deepEqual([sent.length, component.showMissing(), component.missing()], [0, true, [10]]);
    component.answer(9, 2);
    component.comment.set('ok');
    component.save();
    assert.deepEqual(sent, [{ answers: [4, 4, 4, 4, 4, 4, 4, 4, 4, 2], comment: 'ok', language: 'vi' }]);
    assert.deepEqual([component.answered(), component.notice(), component.busy()], [true, 'saved', false]);
    component.remove();
    assert.deepEqual([component.answered(), component.missing().length, component.comment()], [false, 10, '']);
  } finally { injector.destroy(); }
});

test('earlier answers are shown again and a failed save keeps them', () => {
  const answers = [4, 2, 4, 1, 5, 2, 4, 2, 3, 3];
  const { component, injector } = survey(
    { eligible: false, response: { answers, comment: null, language: 'en', submittedAt: '2026-12-25T00:00:00Z' } },
    () => throwError(() => new Error('offline')));
  try {
    assert.deepEqual([component.eligible(), component.answers(), component.language()], [true, answers, 'en']);
    component.save();
    assert.deepEqual([component.notice(), component.answers(), component.busy()], ['failed', answers, false]);
  } finally { injector.destroy(); }
});

test('usability service uses the participant and staff endpoints', () => {
  const injector = createEnvironmentInjector([provideHttpClientTesting(), { provide: HttpClient,
    useFactory: () => new HttpClient(inject(HttpBackend)) }], Injector.NULL as any);
  try {
    const service = runInInjectionContext(injector, () => new UsabilityService());
    const http = injector.get(HttpTestingController);
    service.save({ answers: [], comment: null, language: 'vi' }).subscribe();
    assert.equal(http.expectOne(`${environment.apiUrl}/api/usability`).request.method, 'PUT');
    service.summary().subscribe();
    http.expectOne(`${environment.apiUrl}/api/admin/usability/summary`);
    service.export().subscribe();
    assert.equal(http.expectOne(`${environment.apiUrl}/api/admin/usability/export`).request.responseType, 'blob');
  } finally { injector.destroy(); }
});
