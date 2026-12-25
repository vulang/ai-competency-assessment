import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { ActivatedRoute, Router } from '@angular/router';
import { Subject, of, throwError } from 'rxjs';
import {
  CandidateQuestion, answerKind, answerOptions, buildSubmitPayload, clearDraft, formatTime, loadDraft,
  remainingSeconds, saveDraft, summarize, timerState
} from '../src/app/core/tests/test-attempt';
import { TestRunnerComponent } from '../src/app/features/candidate/test-runner/test-runner.component';

const QUESTIONS: CandidateQuestion[] = [
  { id: 11, type: 'mcq_single', content: 'a', metadata: { options: ['A', 'B'] } },
  { id: 12, type: 'mcq_multi', content: 'b', metadata: { options: ['C', 'D'] } },
  { id: 13, type: 'true_false', content: 'c', metadata: {} },
  { id: 14, type: 'scenario', content: 'd' }
];

function fakeStorage(): Storage {
  const items = new Map<string, string>();
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key)
  } as unknown as Storage;
}

test('time left counts from the server start time and changes state at 5 minutes, 1 minute and zero', () => {
  const start = '2026-01-01T10:00:00Z';
  const at = (time: string) => remainingSeconds(start, 60, Date.parse(`2026-01-01T${time}Z`));
  assert.deepEqual([at('10:00:00'), at('10:54:59'), at('10:59:59.500'), at('11:00:00'), at('12:00:00')], [3600, 301, 1, 0, 0]);
  assert.deepEqual([301, 300, 61, 60, 1, 0].map(timerState),
    ['normal', 'warning', 'warning', 'critical', 'critical', 'expired']);
  assert.deepEqual([3600, 3599, 65, 0].map(formatTime), ['1:00:00', '59:59', '1:05', '0:00']);
});

test('both true/false type names are a single choice of True or False', () => {
  for (const type of ['true_false', 'tf']) {
    assert.equal(answerKind(type), 'single');
    assert.deepEqual(answerOptions({ id: 1, type, content: '', metadata: { options: ['Đúng', 'Sai'] } }), ['True', 'False']);
  }
  assert.deepEqual(['mcq_single', 'mcq_multi', 'scenario', 'short_answer'].map(answerKind), ['single', 'multi', 'text', 'text']);
  assert.deepEqual(answerOptions(QUESTIONS[0]), ['A', 'B']);
});

test('question states treat blank text and empty selections as unanswered', () => {
  const summary = summarize(QUESTIONS, { answers: { 11: 'A', 12: [], 13: 'False', 14: '  \n' }, flagged: [13, 14], currentIndex: 0 });
  assert.deepEqual(summary, { answered: [0, 2], unanswered: [1, 3], flagged: [2, 3] });
});

test('the payload sends every question, with mcq_multi as a JSON array string', () => {
  assert.deepEqual(buildSubmitPayload(QUESTIONS, { 11: 'A', 12: ['D', 'C'], 13: 'True', 14: '' }), { responses: [
    { questionId: 11, answer: 'A' }, { questionId: 12, answer: '["D","C"]' },
    { questionId: 13, answer: 'True' }, { questionId: 14, answer: '' }
  ] });
  assert.equal(buildSubmitPayload(QUESTIONS, { 11: '', 12: [], 13: '', 14: '' }).responses[1].answer, '[]');
});

test('drafts are kept per session and ignore damaged or unrelated data', () => {
  const storage = fakeStorage();
  const empty = { answers: { 11: '', 12: [], 13: '', 14: '' }, flagged: [], currentIndex: 0 };
  assert.deepEqual(loadDraft(storage, 's1', QUESTIONS), empty);

  const attempt = { answers: { 11: 'B', 12: ['C'], 13: 'True', 14: 'text' }, flagged: [12], currentIndex: 2 };
  assert.equal(saveDraft(storage, 's1', attempt), true);
  assert.deepEqual(loadDraft(storage, 's1', QUESTIONS), attempt);
  assert.deepEqual(loadDraft(storage, 's2', QUESTIONS), empty);

  clearDraft(storage, 's1');
  assert.deepEqual(loadDraft(storage, 's1', QUESTIONS), empty);
  for (const damaged of ['{not json', '[]', '{"answers":{"11":["A"],"12":"C","99":"x"},"flagged":[99],"currentIndex":40}']) {
    storage.setItem('test-draft:s1', damaged);
    assert.deepEqual(loadDraft(storage, 's1', QUESTIONS), empty);
  }
  storage.setItem = () => { throw new Error('QuotaExceededError'); };
  assert.equal(saveDraft(storage, 's1', attempt), false);
  storage.removeItem = () => { throw new Error('SecurityError'); };
  assert.doesNotThrow(() => clearDraft(storage, 's1'));
});

test('a failed submit keeps the attempt, a retry succeeds and clears the draft', t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  t.mock.method(console, 'error', () => {});
  const storage = fakeStorage();
  (globalThis as { localStorage?: Storage }).localStorage = storage;
  const posts: unknown[] = [];
  const replies = [throwError(() => ({ status: 500 })), throwError(() => ({ status: 409 })),
    throwError(() => ({ status: 400, error: 'Session already completed.' })), throwError(() => ({ status: 400, error: 'Other' })), of({})];
  const destinations: unknown[] = [];
  const session = { sessionId: 's1', exam: { id: 1, title: 'x', durationMinutes: 60 }, startTime: new Date().toISOString(), questions: QUESTIONS };
  const injector = createEnvironmentInjector([
    { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['sessionId', 's1']]) } } },
    { provide: Router, useValue: { navigate: (path: unknown) => destinations.push(path) } },
    { provide: HttpClient, useValue: { get: () => of(session), post: (_url: string, body: unknown) => { posts.push(body); return replies.shift(); } } }
  ], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new TestRunnerComponent());
    component.ngOnInit();
    component.setAnswer(11, 'A');
    component.toggleOption(12, 'C');

    component.submitTest();
    assert.equal(component.submitError, 'failed');
    assert.equal(component.isSubmitting, false);
    assert.equal(loadDraft(storage, 's1', QUESTIONS).answers[11], 'A');

    component.submitTest();
    assert.equal(component.submitError, 'already-submitted');
    assert.equal(component.isLocked, true);
    component.submitTest();
    assert.equal(component.submitError, 'already-submitted');
    component.submitTest();
    assert.equal(component.submitError, 'failed');
    assert.equal(component.isLocked, false);
    assert.deepEqual(destinations, []);

    component.setAnswer(11, 'A');
    component.submitTest();
    assert.deepEqual(posts[4], posts[0]);
    assert.equal(storage.getItem('test-draft:s1'), null);
    assert.deepEqual(destinations, [['/candidate/results', 's1']]);
    component.ngOnDestroy();
  } finally {
    injector.destroy();
    delete (globalThis as { localStorage?: Storage }).localStorage;
  }
});

test('leaving before the session loads starts no timer', t => {
  t.mock.timers.enable({ apis: ['setInterval'] });
  const pending = new Subject<unknown>();
  const injector = createEnvironmentInjector([
    { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map([['sessionId', 's1']]) } } },
    { provide: Router, useValue: {} },
    { provide: HttpClient, useValue: { get: () => pending } }
  ], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new TestRunnerComponent());
    component.ngOnInit();
    component.ngOnDestroy();
    assert.equal(pending.observed, false);
    assert.equal(component.session, null);
  } finally { injector.destroy(); }
});
