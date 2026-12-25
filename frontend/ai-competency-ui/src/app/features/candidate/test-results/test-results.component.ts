import { Component, ElementRef, OnDestroy, OnInit, ViewChild, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { environment } from '../../../../environments/environment';
import { Chart, RadialLinearScale, RadarController, PointElement, LineElement, Filler, Tooltip } from 'chart.js';
import { ResultGroup, TestResult, formatAnswer, levelLabel, resultGroups } from '../../../core/tests/test-result';

Chart.register(RadialLinearScale, RadarController, PointElement, LineElement, Filler, Tooltip);

@Component({
  selector: 'app-test-results',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './test-results.component.html',
  styleUrl: './test-results.component.scss'
})
export class TestResultsComponent implements OnInit, OnDestroy {
  sessionId = '';
  testType = '';
  result: TestResult | null = null;
  groups: ResultGroup[] = [];
  /** Groups the test did not measure have no place on the chart; zero would be a false score. */
  measuredGroups: ResultGroup[] = [];
  noPointsCount = 0;
  loadFailed = false;
  onlyNoPoints = false;

  readonly formatAnswer = formatAnswer;
  readonly levelLabel = levelLabel;

  @ViewChild('radarChart') private radarChartRef?: ElementRef<HTMLCanvasElement>;
  private chart?: Chart;
  private loading?: Subscription;
  private pendingRender?: ReturnType<typeof setTimeout>;

  private route = inject(ActivatedRoute);
  private http = inject(HttpClient);

  ngOnInit() {
    this.sessionId = this.route.snapshot.paramMap.get('sessionId') || '';
    this.testType = this.route.snapshot.queryParamMap.get('type') || 'standard';
    this.loadResults();
  }

  ngOnDestroy() {
    this.loading?.unsubscribe();
    clearTimeout(this.pendingRender);
    this.chart?.destroy();
  }

  loadResults() {
    this.loadFailed = false;
    const endpoint = this.testType === 'adaptive'
      ? `${environment.apiUrl}/api/adaptivetests/${this.sessionId}/result`
      : `${environment.apiUrl}/api/candidate/tests/sessions/${this.sessionId}/result`;

    this.loading = this.http.get<TestResult>(endpoint)
      .subscribe({
        next: result => {
          this.result = result;
          this.groups = resultGroups(result);
          this.measuredGroups = this.groups.filter(group => group.percent !== null);
          this.noPointsCount = result.responses.filter(response => response.scoreEarned === 0).length;
          // The canvas exists only after the view updates.
          this.pendingRender = setTimeout(() => this.renderChart());
        },
        error: err => {
          console.error('Failed to load test results', err);
          this.loadFailed = true;
        }
      });
  }

  private renderChart() {
    if (!this.radarChartRef) return;
    const canvas = this.radarChartRef.nativeElement;
    const token = (name: string) => getComputedStyle(canvas).getPropertyValue(name).trim();
    const accent = token('--color-primary');
    const font = { family: token('--font-family-base'), size: 12 };

    this.chart = new Chart(canvas, {
      type: 'radar',
      data: {
        labels: this.measuredGroups.map(group => wrapLabel(group.groupName)),
        datasets: [{
          data: this.measuredGroups.map(group => Math.round(group.percent!)),
          borderColor: accent,
          backgroundColor: token('--color-primary-tint'),
          pointBackgroundColor: accent,
          borderWidth: 2,
          fill: true
        }]
      },
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          r: {
            min: 0,
            max: 100,
            ticks: { display: false, stepSize: 25 },
            grid: { color: token('--color-border') },
            angleLines: { color: token('--color-border') },
            pointLabels: { font, color: token('--color-text-main') }
          }
        },
        // Other candidate pages register the legend for the whole app, so it must be turned off here.
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: context => `${context.raw}%` } } }
      }
    });
  }
}

/** Breaks a long group name into short lines so it fits beside the chart. */
function wrapLabel(name: string): string[] {
  return name.split(' ').reduce<string[]>((lines, word) => {
    const last = lines[lines.length - 1];
    return last && `${last} ${word}`.length <= 14 ? [...lines.slice(0, -1), `${last} ${word}`] : [...lines, word];
  }, []);
}
