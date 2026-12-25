import { Component, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterLink } from '@angular/router';
import { Language } from '../../../core/cv/profile-display';
import { ITEM_COUNT, USABILITY_TEXT } from '../../../core/usability/usability-text';
import { UsabilityService } from '../../../core/usability/usability.service';

type Notice = 'saved' | 'removed' | 'failed' | 'loadFailed';

/** The System Usability Scale with an optional comment (thesis §2.13, §3.11). */
@Component({
  selector: 'app-usability-survey',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './usability-survey.component.html',
  styleUrl: './usability-survey.component.scss'
})
export class UsabilitySurveyComponent {
  private readonly service = inject(UsabilityService);

  readonly points = [1, 2, 3, 4, 5];

  language = signal<Language>('vi');
  eligible = signal<boolean | null>(null);
  answers = signal<(number | null)[]>(Array(ITEM_COUNT).fill(null));
  comment = signal('');
  answered = signal(false);
  busy = signal(false);
  showMissing = signal(false);
  notice = signal<Notice | null>(null);

  t = computed(() => USABILITY_TEXT[this.language()]);
  missing = computed(() => this.answers().flatMap((answer, i) => answer === null ? [i + 1] : []));

  constructor() {
    this.service.mine().subscribe({
      next: state => {
        this.eligible.set(state.eligible || state.response !== null);
        if (!state.response) return;
        this.answers.set([...state.response.answers]);
        this.comment.set(state.response.comment ?? '');
        this.language.set(state.response.language);
        this.answered.set(true);
      },
      error: () => this.notice.set('loadFailed')
    });
  }

  answer(item: number, value: number): void {
    this.answers.update(answers => answers.map((a, i) => i === item ? value : a));
    this.notice.set(null);
  }

  save(): void {
    if (this.busy()) return;
    this.showMissing.set(this.missing().length > 0);
    if (this.showMissing()) return;
    this.run(this.service.save({ answers: this.answers() as number[], comment: this.comment(), language: this.language() }), 'saved', () => {
      this.answered.set(true);
    });
  }

  remove(): void {
    if (this.busy()) return;
    this.run(this.service.remove(), 'removed', () => {
      this.answers.set(Array(ITEM_COUNT).fill(null));
      this.comment.set('');
      this.answered.set(false);
    });
  }

  private run(request: ReturnType<UsabilityService['save']>, done: Notice, apply: () => void): void {
    this.busy.set(true);
    this.notice.set(null);
    request.subscribe({
      next: () => { apply(); this.busy.set(false); this.notice.set(done); },
      error: () => { this.busy.set(false); this.notice.set('failed'); }
    });
  }
}
