import { Component, ElementRef, computed, effect, inject, input } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Language, evidenceSegments } from '../../../core/cv/profile-display';
import { ProfileEvidence, ProfileIndicator } from '../../../models/prediction.model';

/** The de-identified CV with the chosen group's evidence highlighted (thesis Appendix J). */
@Component({
  selector: 'app-evidence-viewer',
  standalone: true,
  imports: [CommonModule],
  template: `<pre class="cv-text" tabindex="0"><ng-container *ngFor="let s of segments()"><mark *ngIf="s.evidence.length"
    [title]="titles(s.evidence)">{{ s.text }}</mark><ng-container *ngIf="!s.evidence.length">{{ s.text }}</ng-container></ng-container></pre>`,
  styles: [`
    .cv-text { white-space: pre-wrap; font-family: inherit; font-size: .9rem; max-height: 70vh; overflow: auto;
      background: #f7fafc; border-radius: 6px; padding: 12px; margin: 0; }
    mark { background: #fde68a; padding: 0 1px; border-radius: 2px; }
  `]
})
export class EvidenceViewerComponent {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  text = input.required<string>();
  evidence = input<ProfileEvidence[]>([]);
  language = input<Language>('vi');

  segments = computed(() => evidenceSegments(this.text(), this.evidence()));

  constructor() {
    effect(() => {
      this.segments();
      setTimeout(() => {
        const box = this.host.nativeElement.querySelector('pre');
        const first = box?.querySelector('mark');
        if (box && first) box.scrollTop += first.getBoundingClientRect().top - box.getBoundingClientRect().top - 40;
      });
    });
  }

  titles(evidence: ProfileEvidence[]): string {
    return evidence.map(e => e.indicator).filter((i): i is ProfileIndicator => !!i)
      .map(i => `${i.code}: ${this.language() === 'vi' ? i.textVi : i.textEn}`).join('\n');
  }
}
