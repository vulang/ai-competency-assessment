import { Component, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { USABILITY_TEXT } from '../../../core/usability/usability-text';
import { UsabilityService } from '../../../core/usability/usability.service';
import { UsabilitySummary } from '../../../models/usability.model';
import { saveBlob } from '../../../shared/download';

/** Results of the usability survey (thesis §3.11). */
@Component({
  selector: 'app-usability-admin',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './usability-admin.component.html'
})
export class UsabilityAdminComponent {
  private readonly service = inject(UsabilityService);

  readonly items = USABILITY_TEXT.en.items;

  summary = signal<UsabilitySummary | null>(null);
  error = signal<string | null>(null);

  constructor() {
    this.service.summary().subscribe({
      next: summary => this.summary.set(summary),
      error: () => this.error.set('Could not load the survey results.')
    });
  }

  export(): void {
    this.error.set(null);
    this.service.export().subscribe({
      next: blob => saveBlob(blob, 'usability-responses.csv'),
      error: () => this.error.set('Could not export the responses.')
    });
  }
}
