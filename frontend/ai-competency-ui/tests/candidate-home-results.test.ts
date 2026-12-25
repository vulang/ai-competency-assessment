import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Router } from '@angular/router';
import { of, throwError } from 'rxjs';
import { AuthService } from '../src/app/core/auth/auth.service';
import { FeatureService } from '../src/app/core/features/feature.service';
import { ResultGroup, TestResult, formatAnswer, levelLabel, resultGroups } from '../src/app/core/tests/test-result';
import { CandidateHomeComponent } from '../src/app/features/candidate/home/candidate-home.component';

const group = (percent: number | null, level: ResultGroup['level']): ResultGroup =>
  ({ groupName: 'Data', rawScore: percent, maxScore: 100, percent, level });

test('an unmeasured group is never shown as a zero or pending score', () => {
  assert.deepEqual([group(null, null), group(0, null), group(0, 1), group(60, 2), group(90, 3)].map(levelLabel),
    ['Not measured', 'Pending', 'Basic', 'Intermediate', 'Advanced']);

  const adaptive = { responses: [{ scoreEarned: 1, metadata: { group: 'Data' } }, { scoreEarned: 0, metadata: { group: 'Data' } }] };
  const groups = resultGroups(adaptive as TestResult);
  assert.equal(groups.length, 7);
  assert.deepEqual(groups.filter(g => g.percent !== null).map(g => [g.groupName, g.percent]), [['Data', 50]]);
  const standard = [group(null, null)];
  assert.equal(resultGroups({ groupScores: standard, responses: [] } as unknown as TestResult), standard);
});

test('answers are readable and blank ones say so', () => {
  assert.deepEqual(['["A","B"]', 'True', '42', '', '[]'].map(formatAnswer),
    ['A, B', 'True', '42', 'No answer provided.', 'No answer provided.']);
});

test('home tells a failed load from an empty list, retries, and leads with the standard test', t => {
  t.mock.method(console, 'error', () => {});
  let offline = true;
  const tests = [{ id: 1, isStandard: false }, { id: 2, isStandard: true }];
  const destinations: unknown[] = [];
  const injector = createEnvironmentInjector([
    { provide: AuthService, useValue: { currentUser: () => null } },
    { provide: FeatureService, useValue: { flags$: of({ adaptiveTesting: false }) } },
    { provide: Router, useValue: { navigate: (path: unknown) => destinations.push(path) } },
    { provide: HttpClient, useValue: {
      get: (url: string) => offline ? throwError(() => ({ status: 500 })) : of(url.endsWith('/available') ? tests : []),
      post: () => offline ? throwError(() => ({ status: 404 })) : of({ sessionId: 's1' })
    } }
  ], Injector.NULL as any);
  try {
    const home = runInInjectionContext(injector, () => new CandidateHomeComponent());
    home.ngOnInit();
    assert.deepEqual([home.testsState, home.historyState], ['failed', 'failed']);
    home.startStandardTest();
    assert.match(home.startError!.message, /not been published/);
    assert.equal(home.starting, null);

    offline = false;
    home.loadAvailableTests();
    home.loadPastTests();
    assert.deepEqual([home.testsState, home.historyState, home.pastTests.length], ['ready', 'ready', 0]);
    assert.equal(home.standardTest?.id, 2);
    assert.deepEqual(home.otherTests.map(x => x.id), [1]);
    home.startStandardTest();
    assert.deepEqual(destinations, [['/candidate/test', 's1']]);
  } finally { injector.destroy(); }
});
