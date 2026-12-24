import { Component, ElementRef, OnDestroy, ViewChild, computed, effect, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterLink } from '@angular/router';
import {
  Chart, Filler, Legend, LineElement, PointElement, RadarController, RadialLinearScale, Tooltip
} from 'chart.js';
import { IntegrationService } from '../../../core/integration/integration.service';
import { INTEGRATION_TEXT, cvOutcome, stateLabel, testOutcome } from '../../../core/integration/integration-display';
import { Language } from '../../../core/cv/profile-display';
import { IntegrationGroup, IntegrationReport, IntegrationReportResponse } from '../../../models/integration.model';
import { ProfileIndicator } from '../../../models/prediction.model';

Chart.register(RadarController, RadialLinearScale, PointElement, LineElement, Filler, Tooltip, Legend);

const CV_COLOR = '#2a78d6';
const TEST_COLOR = '#eb6834';

/** A participant's CV and test profiles side by side, with a state and advice per group (thesis §2.12, §2.15). */
@Component({
  selector: 'app-integration-report',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './integration-report.component.html',
  styleUrl: './integration-report.component.scss'
})
export class IntegrationReportComponent implements OnDestroy {
  private readonly canvas = signal<HTMLCanvasElement | null>(null);
  private chart: Chart | null = null;

  @ViewChild('radar') set radar(element: ElementRef<HTMLCanvasElement> | undefined) {
    this.canvas.set(element?.nativeElement ?? null);
  }

  language = signal<Language>('vi');
  response = signal<IntegrationReportResponse | null>(null);
  error = signal(false);

  t = computed(() => INTEGRATION_TEXT[this.language()]);
  advised = computed(() => (this.response()?.report?.groups ?? []).filter(g => g.recommendation));

  constructor() {
    inject(IntegrationService).report().subscribe({
      next: response => this.response.set(response),
      error: () => this.error.set(true)
    });
    effect(() => {
      const [canvas, report] = [this.canvas(), this.response()?.report];
      this.chart?.destroy();
      this.chart = canvas && report ? this.render(canvas, report) : null;
    });
  }

  ngOnDestroy(): void {
    this.chart?.destroy();
  }

  name(group: IntegrationGroup): string {
    return this.language() === 'vi' ? group.nameVi : group.nameEn;
  }

  indicatorText(indicator: ProfileIndicator): string {
    return this.language() === 'vi' ? indicator.textVi : indicator.textEn;
  }

  cv(group: IntegrationGroup): string {
    return cvOutcome(group, this.language());
  }

  test(group: IntegrationGroup): string {
    return testOutcome(group, this.language());
  }

  state(group: IntegrationGroup): string {
    return stateLabel(group.state, this.language());
  }

  private render(canvas: HTMLCanvasElement, report: IntegrationReport): Chart {
    const series = (label: string, color: string, data: (number | null)[], pointStyle: 'circle' | 'rect') => ({
      label, data, pointStyle, borderColor: color, backgroundColor: `${color}1f`, pointBackgroundColor: color,
      pointBorderColor: '#fff', borderWidth: 2, pointRadius: 5, pointHoverRadius: 7
    });
    const groups = report.groups;
    return new Chart(canvas, {
      type: 'radar',
      data: {
        labels: groups.map(g => this.name(g)),
        datasets: [
          series(this.t().cv, CV_COLOR, groups.map(g => g.cvLevel), 'circle'),
          series(this.t().test, TEST_COLOR, groups.map(g => g.testLevel), 'rect')
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          r: {
            min: 0, max: 3,
            ticks: { stepSize: 1, color: '#718096', backdropColor: 'transparent' },
            grid: { color: '#e2e8f0' }, angleLines: { color: '#e2e8f0' },
            pointLabels: { color: '#4a5568', font: { size: 12 } }
          }
        },
        plugins: {
          legend: { position: 'bottom', labels: { usePointStyle: true, color: '#2d3748' } },
          tooltip: {
            callbacks: {
              label: item => {
                const group = groups[item.dataIndex];
                return `${item.dataset.label}: ${item.datasetIndex === 0 ? this.cv(group) : this.test(group)}`;
              }
            }
          }
        }
      }
    });
  }
}
