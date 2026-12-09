import { useEffect, useState } from 'react';
import {
  BarChart, Bar, XAxis, YAxis, Tooltip,
  ResponsiveContainer
} from 'recharts';

export default function Forecasting({ req, facilities }) {
  const [facilityId, setFacilityId] = useState('');
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    let active = true;
    const q = facilityId ? `?facility_id=${facilityId}` : '';
    req('/forecast' + q)
      .then(data => {
        if (active) {
          setRows(data);
          setErr('');
        }
      })
      .catch(error => {
        if (active) {
          setErr(error.message || 'Failed to load forecast');
        }
      });
    return () => {
      active = false;
    };
  }, [facilityId, req]);

  if (err) return <div className="panel" role="alert"><p>{err}</p></div>;
  if (!rows) return <div className="panel" role="status">Loading inventory forecast…</div>;

  const criticalCount = rows.filter(r => r.critical).length;
  const chartData = rows.slice(0, 8).map(r => ({
    name: r.medicine_name.length > 14 ? r.medicine_name.slice(0, 14) + '…' : r.medicine_name,
    Current: r.current_quantity,
    '7d': r.projected_7d,
    '14d': r.projected_14d,
    '30d': r.projected_30d
  }));

  return (
    <div className="stack">
      <section className="panel">
        <div className="forecast-head">
          <div>
            <h2 className="section-title">Deterministic Inventory Forecasting (7 / 14 / 30 Days)</h2>
            <p className="muted">
              Estimates based on current quantity and daily consumption. Does not modify stored inventory. Non-clinical operational estimate.
            </p>
          </div>
          <label>
            Facility filter{' '}
            <select value={facilityId} onChange={e => setFacilityId(e.target.value)}>
              <option value="">All facilities</option>
              {facilities.map(f => (
                <option key={f.id} value={f.id}>{f.name}</option>
              ))}
            </select>
          </label>
        </div>
        <p style={{ marginTop: '8px' }}>
          <b>{rows.length}</b> active batches · <span className="tag red">{criticalCount} critical</span>
        </p>
      </section>

      <section className="panel">
        <h2 className="section-title">Top at-risk projected stock levels</h2>
        {chartData.length === 0 ? (
          <p className="muted">No forecast data is available to chart.</p>
        ) : (
          <>
            <p id="forecast-chart-description" className="sr-only">
              The chart compares current quantities with 7, 14 and 30 day projections
              for up to eight batches. The forecast table below provides the values in text.
            </p>
            <div
              className="chart-container"
              role="img"
              aria-label="Bar chart of current and projected quantities for the top eight at-risk batches"
              aria-describedby="forecast-chart-description"
            >
              <ResponsiveContainer>
                <BarChart data={chartData}>
                  <XAxis dataKey="name" />
                  <YAxis />
                  <Tooltip />
                  <Bar dataKey="Current" fill="#2563eb" />
                  <Bar dataKey="7d" fill="#0ea5e9" />
                  <Bar dataKey="14d" fill="#f59e0b" />
                  <Bar dataKey="30d" fill="#ef4444" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </>
        )}
      </section>

      <section className="panel">
        <h2 className="section-title">Stockout timeline &amp; projections</h2>
        <div
          className="tablewrap"
          role="region"
          aria-label="Forecast table; use arrow keys to scroll horizontally"
          tabIndex={0}
        >
          <table>
            <caption className="sr-only">
              Inventory forecast showing current stock, projected quantities,
              estimated stockout date and status for each medicine batch
            </caption>
            <thead>
              <tr>
                <th scope="col">Medicine</th>
                <th scope="col">Facility</th>
                <th scope="col">Current</th>
                <th scope="col">Daily Use</th>
                <th scope="col">7d Est.</th>
                <th scope="col">14d Est.</th>
                <th scope="col">30d Est.</th>
                <th scope="col">Est. Stockout</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 40).map(r => (
                <tr key={r.batch_id}>
                  <td><b>{r.medicine_name}</b></td>
                  <td>{r.facility_name}</td>
                  <td>{r.current_quantity}</td>
                  <td>{r.daily_consumption}</td>
                  <td>{r.projected_7d}</td>
                  <td>{r.projected_14d}</td>
                  <td>{r.projected_30d}</td>
                  <td>{r.stockout_date || 'N/A'}</td>
                  <td>
                    <span className={'tag ' + (r.critical ? 'red' : 'green')}>
                      {r.critical ? 'CRITICAL' : 'STABLE'}
                    </span>
                  </td>
                </tr>
              ))}
              {rows.length === 0 && (
                <tr><td colSpan="9">No forecast rows are available for this selection.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
