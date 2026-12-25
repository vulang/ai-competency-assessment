import { Component, ElementRef, OnDestroy, OnInit, ViewChild, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { environment } from '../../../../environments/environment';
import {
  Attempt, CandidateQuestion, CandidateSession, answerKind, answerOptions, buildSubmitPayload, clearDraft,
  formatTime, isAnswered, loadDraft, remainingSeconds, saveDraft, summarize, timerState
} from '../../../core/tests/test-attempt';

@Component({
  selector: 'app-test-runner',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './test-runner.component.html',
  styleUrl: './test-runner.component.scss'
})
export class TestRunnerComponent implements OnInit, OnDestroy {
  sessionId = '';
  session: CandidateSession | null = null;
  attempt: Attempt = { answers: {}, flagged: [], currentIndex: 0 };
  summary = summarize([], this.attempt);
  secondsLeft = 0;

  view: 'question' | 'review' = 'question';
  viewAnnouncement = '';
  navigatorOpen = false;
  loadFailed = false;
  draftSaved = true;
  isSubmitting = false;
  submitError: 'failed' | 'already-submitted' | null = null;

  readonly answerKind = answerKind;
  readonly answerOptions = answerOptions;
  readonly formatTime = formatTime;
  readonly timerLabels = {
    normal: 'Time left', warning: 'Under 5 min left', critical: 'Under 1 min left', expired: 'Time is up'
  };
  // Read out only when the state changes, so screen readers do not hear every second.
  readonly timerAnnouncements = {
    normal: '', warning: 'Less than 5 minutes left.', critical: 'Less than 1 minute left.',
    expired: 'Time is up. Your assessment has not been submitted.'
  };

  @ViewChild('viewHeading') private viewHeading?: ElementRef<HTMLElement>;
  private timer?: ReturnType<typeof setInterval>;
  private loading?: Subscription;

  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private http = inject(HttpClient);

  ngOnInit() {
    this.sessionId = this.route.snapshot.paramMap.get('sessionId') || '';
    this.loadSession();
  }

  ngOnDestroy() {
    this.loading?.unsubscribe();
    clearInterval(this.timer);
  }

  loadSession() {
    this.loadFailed = false;
    this.loading = this.http.get<CandidateSession>(`${environment.apiUrl}/api/candidate/tests/sessions/${this.sessionId}`)
      .subscribe({
        next: session => {
          this.session = session;
          this.attempt = loadDraft(localStorage, this.sessionId, session.questions);
          this.summary = summarize(session.questions, this.attempt);
          this.timer = setInterval(() => this.updateTimer(), 1000);
          this.updateTimer();
        },
        error: err => {
          console.error('Failed to load test session', err);
          this.loadFailed = true;
        }
      });
  }

  get questions(): CandidateQuestion[] {
    return this.session?.questions ?? [];
  }

  get currentQuestion(): CandidateQuestion {
    return this.questions[this.attempt.currentIndex];
  }

  /** Answers can no longer change once they are being sent or the server already has them. */
  get isLocked(): boolean {
    return this.isSubmitting || this.submitError === 'already-submitted';
  }

  get timerState() {
    return timerState(this.secondsLeft);
  }

  goTo(index: number) {
    this.attempt.currentIndex = index;
    this.save();
    this.navigatorOpen = false;
    this.show('question');
  }

  openReview() {
    this.navigatorOpen = false;
    this.show('review');
  }

  setAnswer(questionId: number, answer: string) {
    this.attempt.answers[questionId] = answer;
    this.save();
  }

  isSelected(questionId: number, option: string): boolean {
    const answer = this.attempt.answers[questionId];
    return Array.isArray(answer) ? answer.includes(option) : answer === option;
  }

  toggleOption(questionId: number, option: string) {
    const selected = this.attempt.answers[questionId] as string[];
    this.attempt.answers[questionId] = selected.includes(option)
      ? selected.filter(value => value !== option)
      : [...selected, option];
    this.save();
  }

  isFlagged(questionId: number): boolean {
    return this.attempt.flagged.includes(questionId);
  }

  toggleFlag(questionId: number) {
    this.attempt.flagged = this.isFlagged(questionId)
      ? this.attempt.flagged.filter(id => id !== questionId)
      : [...this.attempt.flagged, questionId];
    this.save();
  }

  isAnsweredAt(index: number): boolean {
    return isAnswered(this.attempt.answers[this.questions[index].id]);
  }

  questionLabel(index: number): string {
    return `Question ${index + 1}, ${this.isAnsweredAt(index) ? 'answered' : 'not answered'}` +
      (this.isFlagged(this.questions[index].id) ? ', flagged for review' : '');
  }

  submitTest() {
    if (this.isSubmitting) return;
    this.isSubmitting = true;
    this.submitError = null;

    this.http.post(`${environment.apiUrl}/api/candidate/tests/sessions/${this.sessionId}/submit`,
      buildSubmitPayload(this.questions, this.attempt.answers))
      .subscribe({
        next: () => {
          clearDraft(localStorage, this.sessionId);
          this.router.navigate(['/candidate/results', this.sessionId]);
        },
        error: (err: HttpErrorResponse) => {
          console.error('Failed to submit test', err);
          this.isSubmitting = false;
          // An earlier attempt may have reached the server although its reply was lost.
          const alreadySubmitted = err.status === 409 || err.error === 'Session already completed.';
          if (alreadySubmitted) clearDraft(localStorage, this.sessionId);
          this.submitError = alreadySubmitted ? 'already-submitted' : 'failed';
        }
      });
  }

  private updateTimer() {
    this.secondsLeft = remainingSeconds(this.session!.startTime, this.session!.exam.durationMinutes, Date.now());
    if (this.secondsLeft === 0) clearInterval(this.timer);
  }

  private save() {
    this.summary = summarize(this.questions, this.attempt);
    this.draftSaved = saveDraft(localStorage, this.sessionId, this.attempt);
  }

  /** Moves focus to the new heading so keyboard and screen reader users follow the change. */
  private show(view: 'question' | 'review') {
    this.view = view;
    // Orca does not read a focused heading when the button that led to it is removed, so it is also announced.
    this.viewAnnouncement = view === 'review'
      ? 'Review your answers' : `Question ${this.attempt.currentIndex + 1} of ${this.questions.length}`;
    setTimeout(() => this.viewHeading?.nativeElement.focus());
  }
}
