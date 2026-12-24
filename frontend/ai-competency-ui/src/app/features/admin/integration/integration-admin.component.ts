import { Component, computed, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { STAFF_PURPOSES } from '../../../core/cv/cv-display';
import { PREDICTION_ERRORS, predictionError } from '../../../core/cv/profile-display';
import { IntegrationService } from '../../../core/integration/integration.service';
import { STATES, caseRows, cvOutcome, stateLabel, testOutcome } from '../../../core/integration/integration-display';
import { COMPETENCY_GROUPS, LEVEL_NAMES, groupName } from '../../../core/tests/blueprint';
import { ComparedLevels, IntegrationCase, IntegrationState, IntegrationStatistics, IntegrationSummary } from '../../../models/integration.model';
import { saveBlob } from '../../../shared/download';

/** Agreement between CV and test profiles over all participants (thesis §2.13, §3.9, Table 3.9). */
@Component({
  selector: 'app-integration-admin',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './integration-admin.component.html'
})
export class IntegrationAdminComponent {
  private readonly service = inject(IntegrationService);

  readonly purposes = STAFF_PURPOSES;
  readonly states = STATES;
  readonly groups = COMPETENCY_GROUPS;
  readonly cvLevels = ['Insufficient evidence', ...Object.values(LEVEL_NAMES)];
  readonly testLevels = Object.values(LEVEL_NAMES);

  summary = signal<IntegrationSummary | null>(null);
  matrixGroup = signal('');
  purpose = signal('');
  cases = signal<IntegrationCase[] | null>(null);
  stateFilter = signal('');
  groupFilter = signal('');
  error = signal<string | null>(null);

  rows = computed(() => { const s = this.summary(); return s ? [...s.groups, s.total] : []; });
  matrix = computed(() => (this.summary()?.groups.find(g => g.group === this.matrixGroup()) ?? this.summary()?.total)?.matrix ?? []);
  shownCases = computed(() => caseRows(this.cases() ?? [], this.stateFilter(), this.groupFilter()));

  constructor() {
    this.service.summary().subscribe({
      next: summary => this.summary.set(summary),
      error: () => this.error.set('Could not load the comparison.')
    });
  }

  loadCases(): void {
    this.error.set(null);
    if (!this.purpose()) { this.error.set(PREDICTION_ERRORS['purpose_required']); return; }
    this.service.cases(this.purpose()).subscribe({
      next: cases => this.cases.set(cases),
      error: (error: HttpErrorResponse) => this.error.set(predictionError(error, 'Could not load the cases.'))
    });
  }

  export(): void {
    this.error.set(null);
    this.service.export().subscribe({
      next: blob => saveBlob(blob, 'cv-test-agreement.csv'),
      error: () => this.error.set('Could not export the table.')
    });
  }

  name(code: string | null): string {
    return code ? groupName(code) : 'All groups';
  }

  label(state: IntegrationState | null): string {
    return stateLabel(state, 'en');
  }

  share(row: IntegrationStatistics, state: IntegrationState): number | null {
    return row.compared ? row.states[state] / row.compared : null;
  }

  cv(row: ComparedLevels): string {
    return cvOutcome(row, 'en');
  }

  test(row: ComparedLevels): string {
    return testOutcome(row, 'en');
  }
}
