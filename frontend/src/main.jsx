
import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, Package, AlertTriangle, Truck, ClipboardList,
  FlaskConical, Brain, RefreshCw, Download, Search, Menu,
  ShieldCheck, ArrowRightLeft, X
} from 'lucide-react';
import './style.css';

const API = `${import.meta.env.VITE_API_URL || 'http://localhost:8000'}/api`;
const Forecasting = lazy(() => import('./Forecasting.jsx'));

function App() {
  const [page, setPage] = useState('Overview');
  const [data, setData] = useState({});
  const [dataLoaded, setDataLoaded] = useState(false);
  const [loadingData, setLoadingData] = useState(true);
  const [batches, setBatches] = useState([]);
  const [facilities, setFacilities] = useState([]);
  const [meds, setMeds] = useState([]);
  const [transfers, setTransfers] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [query, setQuery] = useState('');
  const [question, setQuestion] = useState('Which medicines may run out first?');
  const [answer, setAnswer] = useState('');
  const [busy, setBusy] = useState(false);
  const [role, setRole] = useState('ADMIN');
  const [msg, setMsg] = useState('');
  const [msgType, setMsgType] = useState('status');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const pageHeadingRef = useRef(null);
  const previousPage = useRef(page);

  const [transferForm, setTransferForm] = useState({
    batch_id: '',
    donor_id: '',
    recipient_id: '',
    quantity: '',
    transport_days: 2,
    expiry_buffer_days: 7,
    notes: ''
  });

  const req = useCallback(async (path, opts = {}) => {
    const r = await fetch(API + path, {
      ...opts,
      headers: {
        'Content-Type': 'application/json',
        'X-Demo-User': 'demo-user',
        'X-Demo-Role': role,
        ...opts.headers
      }
    });

    const j = await r.json();

    if (!r.ok) {
      throw Error(j.detail || 'Request failed');
    }

    return j;
  }, [role]);

  function notify(message, type = 'status') {
    setMsgType(type);
    setMsg(message);
  }

  async function load() {
    setLoadingData(true);
    try {
      const [d, b, f, m, t, a] = await Promise.all(
        [
          '/dashboard',
          '/batches',
          '/facilities',
          '/medicines',
          '/transfers',
          '/alerts'
        ].map(x => req(x))
      );

      setData(d);
      setBatches(b);
      setFacilities(f);
      setMeds(m);
      setTransfers(t);
      setAlerts(a);
      setDataLoaded(true);
    } catch (e) {
      notify(
        'Backend unavailable: ' +
        e.message +
        ' — start FastAPI on port 8000.',
        'error'
      );
    } finally {
      setLoadingData(false);
    }
  }

  useEffect(() => {
    if (previousPage.current !== page) {
      previousPage.current = page;
      pageHeadingRef.current?.focus();
    }
  }, [page]);

  useEffect(() => {
    load();
  }, [role]);

  async function action(fn) {
    try {
      setBusy(true);
      setMsg('');
      await fn();
      notify('Action completed successfully.');
      await load();
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  }

  // CREATE TRANSFER
  async function createTransfer(e) {
    e.preventDefault();

    const payload = {
      batch_id: Number(transferForm.batch_id),
      donor_id: Number(transferForm.donor_id),
      recipient_id: Number(transferForm.recipient_id),
      quantity: Number(transferForm.quantity),
      transport_days: Number(transferForm.transport_days),
      expiry_buffer_days: Number(transferForm.expiry_buffer_days),
      notes: transferForm.notes
    };

    try {
      setBusy(true);
      setMsg('');

      await req('/transfers', {
        method: 'POST',
        body: JSON.stringify(payload)
      });

      setTransferForm({
        batch_id: '',
        donor_id: '',
        recipient_id: '',
        quantity: '',
        transport_days: 2,
        expiry_buffer_days: 7,
        notes: ''
      });

      await load();
      notify('Transfer request created successfully!');
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  }

  const menu = [
    ['Overview', Activity],
    ['Inventory', Package],
    ['Intelligence', Brain],
    ['Forecasting', Activity],
    ['Redistribution', ArrowRightLeft],
    ['Transfers', Truck],
    ['Alerts', AlertTriangle],
    ['Cold Chain', FlaskConical],
    ['Simulator', RefreshCw],
    ['Assistant', Brain],
    ['Reports', Download],
    ['Audit Trail', ClipboardList]
  ];

  const riskColor = x =>
    x === 'CRITICAL' || x === 'EXPIRED'
      ? 'red'
      : x === 'HIGH'
      ? 'orange'
      : x === 'MEDIUM'
      ? 'gold'
      : 'green';

  function navigateTo(n) {
    setPage(n);
    setMobileMenuOpen(false);
    if (page === n) {
      pageHeadingRef.current?.focus();
    }
  }

  const filteredBatches = batches.filter(b =>
    (b.medicine + b.batch_number)
      .toLowerCase()
      .includes(query.toLowerCase())
  );

  return (
    <div className="shell">
      <a href="#main-content" className="skip-link">Skip to main content</a>
      <aside className={mobileMenuOpen ? 'mobile-open' : ''}>
        <div className="brand">
          <div className="logo" aria-hidden="true">＋</div>
          <div>
            <b>MediSupply <i>AI</i></b>
            <small>Predict. Prevent. Redistribute.</small>
          </div>

          <button
            type="button"
            className="mobile-menu-toggle"
            onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
            aria-label={mobileMenuOpen ? 'Close navigation' : 'Open navigation'}
            aria-expanded={mobileMenuOpen}
            aria-controls="primary-navigation"
          >
            {mobileMenuOpen ? <X size={23} /> : <Menu size={23} />}
          </button>
        </div>

        <nav id="primary-navigation" aria-label="Primary navigation">
          <div className="navlabel">WORKSPACE</div>
          {menu.map(([n, I]) => (
            <button
              key={n}
              type="button"
              className={'nav ' + (page === n ? 'active' : '')}
              onClick={() => navigateTo(n)}
              aria-current={page === n ? 'page' : undefined}
            >
              <I size={17} aria-hidden="true" />
              {n}
            </button>
          ))}
        </nav>

        <div className="sidebottom">
          <ShieldCheck size={17} aria-hidden="true" />
          Demo access · role-based API checks
        </div>
      </aside>

      <main id="main-content" tabIndex="-1">
        <header>
          <div>
            <small>HEALTHCARE SUPPLY INTELLIGENCE</small>
            <h1 ref={pageHeadingRef} tabIndex="-1">{page}</h1>
          </div>

          <div className="headright">
            <label className="sr-only" htmlFor="demo-role">Select demo user role</label>
            <select
              id="demo-role"
              value={role}
              onChange={e => setRole(e.target.value)}
            >
              <option>ADMIN</option>
              <option>FACILITY_MANAGER</option>
              <option>PROCUREMENT_OFFICER</option>
              <option>INVENTORY_OFFICER</option>
            </select>

            <button
              type="button"
              className="outline"
              onClick={load}
              disabled={busy}
            >
              <RefreshCw size={15} aria-hidden="true" />
              Refresh
            </button>
          </div>
        </header>

        {msg && (
          <div
            id="app-notice"
            className={'notice ' + msgType}
            role={msgType === 'error' ? 'alert' : 'status'}
            aria-live={msgType === 'error' ? 'assertive' : 'polite'}
            aria-atomic="true"
          >
            {msg}
          </div>
        )}
        {loadingData && (
          <p className="muted" role="status" aria-live="polite">
            Loading application data…
          </p>
        )}

        {page === 'Overview' && (
          <>
            <div className="hero">
              <div>
                <span className="pill">LIVE SYNTHETIC DEMO</span>
                <h2>Prevent the next medicine stockout.</h2>
                <p>
                  One connected view of medicine availability,
                  expiry risk and redistribution opportunities.
                </p>
              </div>
              <div className="heroicon" aria-hidden="true">✚</div>
            </div>

            <div className="stats">
              {[
                ['Facilities', data.facilities, '🏥'],
                ['Medicines', data.medicines, '💊'],
                ['Available units', data.total_units, '📦'],
                ['Critical batches', data.critical_batches, '⚠️'],
                ['Near expiry', data.near_expiry_batches, '⌛'],
                ['Pending transfers', data.pending_transfers, '🚚']
              ].map(([n, v, ic]) => (
                <div className="stat" key={n}>
                  <span aria-hidden="true">{ic}</span>
                  <small>{n}</small>
                  <b>{v ?? '—'}</b>
                </div>
              ))}
            </div>

            <div className="grid2">
              <section className="panel">
                <h2 className="section-title">Inventory health</h2>
                <div className="health">
                  <strong>{data.inventory_health ?? 0}%</strong>
                  <span>Based on batches not currently critical</span>
                </div>
                <div
                  className="meter"
                  role="progressbar"
                  aria-label="Inventory health"
                  aria-valuemin="0"
                  aria-valuemax="100"
                  aria-valuenow={Math.min(
                    100,
                    Math.max(0, Number(data.inventory_health) || 0)
                  )}
                  aria-valuetext={`${Math.min(100, Math.max(0, Number(data.inventory_health) || 0))}% inventory health`}
                >
                  <div
                    style={{
                      width: (data.inventory_health || 0) + '%'
                    }}
                  />
                </div>
                <p className="muted">
                  Open alerts: {data.open_alerts ?? 0}
                </p>
              </section>

              <section className="panel">
                <h2 className="section-title">Network snapshot</h2>
                <div className="network">
                  {facilities.map(f => (
                    <div className="facility" key={f.id}>
                      <span aria-hidden="true">＋</span>
                      <b>{f.name}</b>
                      <small>{f.region} region</small>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          </>
        )}

        {page === 'Inventory' && (
          <section className="panel">
            <div className="panelhead">
              <h2 className="section-title">Medicine batches</h2>
              <label className="sr-only" htmlFor="inventory-search">
                Search medicines or batch numbers
              </label>
              <input
                type="search"
                id="inventory-search"
                placeholder="Search medicine or batch…"
                value={query}
                onChange={e => setQuery(e.target.value)}
              />
            </div>

            <div
              className="tablewrap"
              role="region"
              aria-label="Inventory table; use arrow keys to scroll horizontally"
              tabIndex={0}
            >
              <table>
                <caption className="sr-only">
                  Medicine inventory with facility, quantity, stock cover,
                  expiry date, stock risk and batch status
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Medicine / Batch</th>
                    <th scope="col">Facility</th>
                    <th scope="col">Qty</th>
                    <th scope="col">Stock cover (days)</th>
                    <th scope="col">Expiry</th>
                    <th scope="col">Stock risk</th>
                    <th scope="col">Batch status</th>
                  </tr>
                </thead>

                <tbody>
                  {filteredBatches.map(b => (
                      <tr key={b.id}>
                        <td>
                          <b>{b.medicine}</b>
                          <small>{b.batch_number}</small>
                        </td>
                        <td>{b.facility}</td>
                        <td>{b.quantity}</td>
                        <td>{b.stock.days_remaining ?? '—'}</td>
                        <td>{b.expiry_date}</td>
                        <td>
                          <span className={'tag ' + riskColor(b.stock.risk)}>
                            {b.stock.risk}
                          </span>
                        </td>
                        <td>
                          {b.status}
                          <small>
                            <a
                              href={API + '/batches/' + b.id + '/qr'}
                              target="_blank"
                              rel="noreferrer"
                              aria-label={`QR code for batch ${b.batch_number} (opens in a new tab)`}
                            >QR</a>
                            {' · '}
                            <a
                              href={API + '/batches/' + b.id + '/barcode'}
                              target="_blank"
                              rel="noreferrer"
                              aria-label={`Barcode for batch ${b.batch_number} (opens in a new tab)`}
                            >Barcode</a>
                            {' · '}
                            <a
                              href={API + '/scan/' + encodeURIComponent(b.batch_number)}
                              target="_blank"
                              rel="noreferrer"
                              aria-label={`Manual lookup for batch ${b.batch_number} (opens in a new tab)`}
                            >Manual lookup</a>
                          </small>
                        </td>
                      </tr>
                    ))}
                  {dataLoaded && filteredBatches.length === 0 && (
                      <tr><td colSpan="7">No medicine batches match this search.</td></tr>
                  )}
                </tbody>
              </table>
            </div>

            <p className="muted">
              FEFO is available by facility and medicine through
              /api/fefo/{'{facility_id}'}/{'{medicine_id}'}.
            </p>
          </section>
        )}

        {page === 'Intelligence' && <Intelligence req={req} />}

        {page === 'Redistribution' && (
          <section className="panel">
            <h2 className="section-title">Suggested donor → recipient matches</h2>
            <p className="muted">
              Suggestions are calculated from donor surplus after
              safety stock and transit consumption, and recipient
              projected need.
            </p>
            <Intelligence req={req} onlyRedistribution />
          </section>
        )}

        {/* TRANSFERS PAGE */}
        {page === 'Transfers' && (
          <section className="panel">
            <h2 className="section-title">Create a new transfer</h2>

            <p className="muted">
              Submit a transfer request. The backend validates donor
              surplus, recipient need and expiry safety.
            </p>

            <p className="muted">Fields marked * are required.</p>
            <form className="transferform" onSubmit={createTransfer}>
              <label>
                Select batch <span aria-hidden="true">*</span>
                <select
                  required
                  value={transferForm.batch_id}
                  onChange={e => {
                    const selected = batches.find(
                      b => b.id === Number(e.target.value)
                    );
                    setTransferForm({
                      ...transferForm,
                      batch_id: e.target.value,
                      donor_id: selected
                        ? String(selected.facility_id)
                        : ''
                    });
                  }}
                >
                  <option value="">Choose a batch</option>
                  {batches
                    .filter(b => b.status === 'AVAILABLE')
                    .map(b => (
                      <option key={b.id} value={b.id}>
                        {b.medicine} · {b.batch_number} · {b.facility}
                        {' · '}{b.quantity} units
                      </option>
                    ))}
                </select>
              </label>

              <label>
                Donor facility <span aria-hidden="true">*</span>
                <select
                  required
                  value={transferForm.donor_id}
                  onChange={e =>
                    setTransferForm({
                      ...transferForm,
                      donor_id: e.target.value
                    })
                  }
                >
                  <option value="">Choose donor facility</option>
                  {facilities.map(f => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                Recipient facility <span aria-hidden="true">*</span>
                <select
                  required
                  value={transferForm.recipient_id}
                  onChange={e =>
                    setTransferForm({
                      ...transferForm,
                      recipient_id: e.target.value
                    })
                  }
                >
                  <option value="">Choose recipient facility</option>
                  {facilities.map(f => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                Transfer quantity <span aria-hidden="true">*</span>
                <input
                  type="number"
                  min="1"
                  required
                  placeholder="Enter units"
                  value={transferForm.quantity}
                  onChange={e =>
                    setTransferForm({
                      ...transferForm,
                      quantity: e.target.value
                    })
                  }
                />
              </label>

              <label>
                Transport days <span aria-hidden="true">*</span>
                <input
                  type="number"
                  min="0"
                  required
                  value={transferForm.transport_days}
                  onChange={e =>
                    setTransferForm({
                      ...transferForm,
                      transport_days: e.target.value
                    })
                  }
                />
              </label>

              <label>
                Expiry buffer days <span aria-hidden="true">*</span>
                <input
                  type="number"
                  min="0"
                  required
                  value={transferForm.expiry_buffer_days}
                  onChange={e =>
                    setTransferForm({
                      ...transferForm,
                      expiry_buffer_days: e.target.value
                    })
                  }
                />
              </label>

              <label className="fullwidth">
                Notes
                <input
                  type="text"
                  placeholder="Optional transfer notes"
                  value={transferForm.notes}
                  onChange={e =>
                    setTransferForm({
                      ...transferForm,
                      notes: e.target.value
                    })
                  }
                />
              </label>

              <button
                className="primary"
                type="submit"
                disabled={busy}
              >
                {busy ? 'Creating transfer...' : 'Create transfer'}
              </button>
            </form>

            <h2 className="section-title">Transfer lifecycle</h2>
            <p className="muted">
              Pending → Approved → Dispatched → In Transit → Delivered.
              Approval deducts donor inventory once.
            </p>

            {dataLoaded && transfers.length === 0 && (
              <p className="muted">No transfers created yet.</p>
            )}

            {transfers.map(t => (
              <div className="transfer" key={t.id}>
                <div>
                  <b>#{t.id} · {t.medicine}</b>
                  <p>
                    {t.donor} → {t.recipient} · {t.quantity} units
                    {' · '}ETA {t.eta}
                  </p>
                  <span className="tag blue">{t.status}</span>
                </div>

                <div className="actions">
                  {({
                    PENDING: ['APPROVE', 'REJECT'],
                    APPROVED: ['DISPATCH', 'CANCEL'],
                    DISPATCHED: ['IN_TRANSIT'],
                    IN_TRANSIT: ['DELIVER']
                  })[t.status]?.map(a => (
                    <button
                      key={a}
                      type="button"
                      className="smallbtn"
                      disabled={busy}
                      aria-label={`${a.toLowerCase()} transfer ${t.id}`}
                      onClick={() =>
                        action(() =>
                          req('/transfers/' + t.id + '/action', {
                            method: 'POST',
                            body: JSON.stringify({
                              action: a,
                              note: 'Actioned in demo console'
                            })
                          })
                        )
                      }
                    >
                      {a}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </section>
        )}

        {page === 'Forecasting' && (
          <Suspense fallback={<div className="panel" role="status">Loading forecast…</div>}>
            <Forecasting req={req} facilities={facilities} />
          </Suspense>
        )}

        {page === 'Alerts' && (
          <section className="panel">
            <h2 className="section-title">Smart alert center</h2>
            {dataLoaded && alerts.length === 0 && (
              <p className="muted">No alerts are available.</p>
            )}
            {alerts.map(a => (
              <div className="alertrow" key={a.id}>
                <div>
                  <span className={'tag ' + riskColor(a.severity)}>
                    {a.severity}
                  </span>
                  <b>{a.kind}</b>
                  <p>{a.message}</p>
                  <small>{a.created_at}</small>
                </div>

                <div className="actions">
                  {['READ', 'UNREAD', 'RESOLVED'].map(s => (
                    <button
                      key={s}
                      type="button"
                      className="smallbtn"
                      disabled={busy}
                      aria-label={`${s.toLowerCase()} alert ${a.kind} ${a.id}`}
                      onClick={() =>
                        action(() =>
                          req('/alerts/' + a.id + '/state', {
                            method: 'POST',
                            body: JSON.stringify({ state: s })
                          })
                        )
                      }
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </section>
        )}

        {page === 'Cold Chain' && (
          <ColdChain batches={batches} dataLoaded={dataLoaded} action={action} req={req} />
        )}

        {page === 'Simulator' && <Simulator req={req} />}

        {page === 'Assistant' && (
          <section className="panel assistant">
            <h2 className="section-title"><Brain aria-hidden="true" /> Supply decision assistant</h2>
            <p className="muted">
              Answers are grounded in current application data.
              The deterministic fallback is active; Gemini integration
              is not configured in this package.
            </p>

            <label htmlFor="assistant-question">
              Ask a question about medicine supply (required)
            </label>
            <textarea
              id="assistant-question"
              required
              value={question}
              onChange={e => setQuestion(e.target.value)}
            />

            <button
              type="button"
              className="primary"
              disabled={busy || !question.trim()}
              onClick={() =>
                action(async () => {
                  let r = await req(
                    '/assistant?question=' + encodeURIComponent(question)
                  );
                  setAnswer(r.answer);
                })
              }
            >
              Ask MediSupply AI
            </button>

            {answer && (
              <div className="answer" role="status" aria-live="polite">
                {answer}
              </div>
            )}
          </section>
        )}

        {page === 'Reports' && (
          <section className="panel">
            <h2 className="section-title">Download PDF reports</h2>
            <div className="reportgrid">
              {[
                'inventory', 'stockouts', 'expiry',
                'procurement', 'transfers', 'alerts', 'audit'
              ].map(x => (
                <button
                  key={x}
                  type="button"
                  className="report-card"
                  aria-label={`Download ${x} PDF report`}
                  onClick={async () => {
                    try {
                      setMsg('');
                      const res = await fetch(API + '/reports/' + x, {
                        headers: {
                          'X-Demo-User': 'demo-user',
                          'X-Demo-Role': role
                        }
                      });
                      if (!res.ok) {
                        const err = await res.json().catch(() => ({}));
                        throw new Error(err.detail || `Failed to download ${x} report (${res.status})`);
                      }
                      const blob = await res.blob();
                      const url = URL.createObjectURL(blob);
                      const a = document.createElement('a');
                      a.href = url;
                      a.download = `medisupply-${x}-report.pdf`;
                      document.body.appendChild(a);
                      a.click();
                      a.remove();
                      setTimeout(() => URL.revokeObjectURL(url), 1000);
                      notify(`${x[0].toUpperCase() + x.slice(1)} PDF download started.`);
                    } catch (err) {
                      notify(err.message || 'Failed to download report', 'error');
                    }
                  }}
                >
                  <Download size={18} aria-hidden="true" />
                  <b>{x[0].toUpperCase() + x.slice(1)}</b>
                  <small>Generate PDF</small>
                </button>
              ))}
            </div>
          </section>
        )}

        {page === 'Audit Trail' && <Audit req={req} />}

        <footer>
          MediSupply AI · Synthetic demonstration data ·
          Not for clinical decision-making
        </footer>
      </main>
    </div>
  );
}

function Intelligence({ req, onlyRedistribution = false }) {
  const [d, setD] = useState(null);
  const [smartRedist, setSmartRedist] = useState([]);
  const [smartProc, setSmartProc] = useState([]);
  const [statusMsg, setStatusMsg] = useState('');
  const [statusType, setStatusType] = useState('status');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);

  async function loadAll() {
    setLoading(true);
    try {
      const [intel, redist, proc] = await Promise.all([
        req('/intelligence'),
        req('/redistribution/smart'),
        req('/procurement/smart')
      ]);
      setD(intel);
      setSmartRedist(redist || []);
      setSmartProc(proc || []);
    } catch (e) {
      setStatusType('error');
      setStatusMsg(e.message || 'Failed to load intelligence');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, []);

  async function convertToTransfer(item) {
    try {
      setBusyId(`${item.batch_id}-${item.recipient_id}`);
      setStatusMsg('');
      await req('/transfers', {
        method: 'POST',
        body: JSON.stringify({
          batch_id: item.batch_id,
          donor_id: item.donor_id,
          recipient_id: item.recipient_id,
          quantity: item.suggested_quantity,
          transport_days: item.transport_days || 2,
          notes: 'Converted from Smart Redistribution Planner'
        })
      });
      setStatusMsg(`Transfer created: ${item.suggested_quantity} units of ${item.medicine_name} (${item.donor_name} -> ${item.recipient_name})`);
      setStatusType('status');
      await loadAll();
    } catch (e) {
      setStatusType('error');
      setStatusMsg(e.message || 'Transfer creation failed');
    } finally {
      setBusyId(null);
    }
  }

  if (!d && loading) return <div className="panel" role="status">Loading intelligence…</div>;
  if (!d) {
    return (
      <div className="panel">
        <p role="alert">{statusMsg || 'Unable to load intelligence.'}</p>
        <button type="button" className="outline" disabled={loading} onClick={() => {
          setStatusMsg('');
          loadAll();
        }}>
          Retry loading intelligence
        </button>
      </div>
    );
  }

  return (
    <div className="grid2">
      {statusMsg && (
        <div
          className="panel fullwidth"
          role={statusType === 'error' ? 'alert' : 'status'}
          aria-live={statusType === 'error' ? 'assertive' : 'polite'}
        >
          <p>{statusMsg}</p>
        </div>
      )}

      {!onlyRedistribution && (
        <>
          <section className="panel">
            <h2 className="section-title">Stockout risks</h2>
            {d.stockout_risks.length === 0 && (
              <p className="muted">No stockout risks identified.</p>
            )}
            {d.stockout_risks.map((b, i) => (
              <p className="line" key={b.id || i}>
                <b>{b.medicine}</b> · {b.facility} ·
                {' '}{b.stock.days_remaining} days
                <span className={'tag ' +
                  (b.stock.risk === 'CRITICAL' ? 'red' : 'orange')}>
                  {b.stock.risk}
                </span>
              </p>
            ))}
          </section>

          <section className="panel">
            <h2 className="section-title">Expiry intelligence</h2>
            {d.expiry_risks.length === 0 && (
              <p className="muted">No expiry risks identified.</p>
            )}
            {d.expiry_risks.map((b, i) => (
              <p className="line" key={b.id || i}>
                <b>{b.medicine}</b> · {b.facility} ·
                {' '}{b.expiry.days_to_expiry} days to expiry
              </p>
            ))}
          </section>
        </>
      )}

      <section className="panel">
        <h2 className="section-title">Smart redistribution planner ({smartRedist.length})</h2>
        {smartRedist.length === 0 && (
          <p className="muted">No safe redistribution opportunities available.</p>
        )}
        {smartRedist.slice(0, 35).map((x, i) => {
          const key = `${x.batch_id}-${x.recipient_id}`;
          return (
            <div className="line" key={key || i} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
              <div>
                <b>{x.medicine_name}</b> ({x.batch_number})<br />
                <small>
                  {x.donor_name} (surplus {x.donor_surplus}) → {x.recipient_name} (need {x.recipient_need}) · Suggest <b>{x.suggested_quantity}</b> units
                </small>
              </div>
              <button
                type="button"
                className="smallbtn"
                disabled={busyId === key}
                onClick={() => convertToTransfer(x)}
                aria-label={`Create transfer of ${x.suggested_quantity} units of ${x.medicine_name} to ${x.recipient_name}`}
              >
                {busyId === key ? 'Creating…' : 'Convert to Transfer'}
              </button>
            </div>
          );
        })}
      </section>

      {!onlyRedistribution && (
        <section className="panel">
          <h2 className="section-title">Smart procurement prioritization ({smartProc.length})</h2>
          {smartProc.length === 0 && (
            <p className="muted">All inventory levels are above reorder targets.</p>
          )}
          {smartProc.slice(0, 25).map((b, i) => (
            <div className="line" key={b.batch_id || i}>
              <span className={'tag ' + (b.urgency === 'CRITICAL' ? 'red' : b.urgency === 'HIGH' ? 'orange' : 'gold')}>
                {b.urgency}
              </span>{' '}
              <b>{b.medicine_name}</b> · {b.facility_name}: order <b>{b.recommended_order}</b> units
              <br />
              <small className="muted">{b.reason}</small>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function ColdChain({ batches, dataLoaded, action, req }) {
  const [id, setId] = useState('');
  const [temp, setTemp] = useState('');
  const [note, setNote] = useState('');

  const cold = batches.filter(b => b.temperature_sensitive);

  return (
    <section className="panel">
      <h2 className="section-title">
        Cold-chain monitor
        <span className="tag gold">SIMULATED READINGS</span>
      </h2>

      <p className="muted">
        Illustrative values only. No physical IoT sensors are connected.
      </p>

      <p className="muted">Fields marked * are required.</p>
      <label htmlFor="cold-chain-batch">
        Temperature-sensitive batch <span aria-hidden="true">*</span>
      </label>
      <select
        id="cold-chain-batch"
        required
        value={id}
        onChange={e => setId(e.target.value)}
      >
        <option value="">Select temperature-sensitive batch</option>
        {cold.map(b => (
          <option key={b.id} value={b.id}>
            {b.batch_number} · {b.facility}
          </option>
        ))}
      </select>

      <label htmlFor="cold-chain-temperature">
        Temperature in degrees Celsius <span aria-hidden="true">*</span>
      </label>
      <input
        id="cold-chain-temperature"
        type="number"
        step="any"
        required
        placeholder="Temperature °C"
        value={temp}
        onChange={e => setTemp(e.target.value)}
      />

      <button
        type="button"
        className="primary"
        disabled={!id || temp === '' || !Number.isFinite(Number(temp))}
        onClick={() =>
          action(() =>
            req('/temperature', {
              method: 'POST',
              body: JSON.stringify({
                batch_id: Number(id),
                temperature: Number(temp)
              })
            })
          )
        }
      >
        Record simulated reading
      </button>

      <h2 className="section-title subsection-title">Held batches</h2>

      {dataLoaded && cold.length === 0 && (
        <p className="muted">No temperature-sensitive batches are available.</p>
      )}
      {dataLoaded && cold.length > 0 && !cold.some(b => b.status === 'HOLD') && (
        <p className="muted">No batches are currently on hold.</p>
      )}
      {cold.filter(b => b.status === 'HOLD').map(b => (
        <div className="transfer" key={b.id}>
          <b>{b.batch_number} · HOLD</b>

          <label htmlFor={`inspection-note-${b.id}`}>
            Inspection note for batch {b.batch_number} <span aria-hidden="true">*</span>
          </label>
          <input
            id={`inspection-note-${b.id}`}
            type="text"
            required
            placeholder="Inspection note"
            value={note}
            onChange={e => setNote(e.target.value)}
          />

          <button
            type="button"
            disabled={!note.trim()}
            aria-label={`Release batch ${b.batch_number} after inspection`}
            onClick={() =>
              action(() =>
                req('/batches/' + b.id + '/release', {
                  method: 'POST',
                  body: JSON.stringify({ inspection_note: note })
                })
              )
            }
          >
            Release after inspection
          </button>
        </div>
      ))}
    </section>
  );
}

function Simulator({ req }) {
  const [d, setD] = useState(20);
  const [delay, setDelay] = useState(0);
  const [cut, setCut] = useState(0);
  const [out, setOut] = useState([]);
  const [hasRun, setHasRun] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function runSimulation() {
    try {
      setBusy(true);
      setError('');

      const result = await req('/simulate', {
        method: 'POST',
        body: JSON.stringify({
          demand_change_pct: d,
          delay_days: delay,
          stock_reduction_pct: cut
        })
      });

      setOut(result.results || []);
      setHasRun(true);
    } catch (e) {
      setError(e.message || 'Simulation failed');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-busy={busy}>
      <h2 className="section-title">What-if scenario simulator</h2>
      <p className="muted">
        All results are projections. Stored inventory is never changed.
      </p>

      <label htmlFor="demand-change">
        Demand change: {d}%
        <input
          id="demand-change"
          type="range"
          min="-30"
          max="60"
          value={d}
          onChange={e => setD(+e.target.value)}
        />
      </label>

      <label htmlFor="transport-delay">
        Procurement / transport delay: {delay} days
        <input
          id="transport-delay"
          type="range"
          min="0"
          max="30"
          value={delay}
          onChange={e => setDelay(+e.target.value)}
        />
      </label>

      <label htmlFor="stock-reduction">
        Sudden stock reduction: {cut}%
        <input
          id="stock-reduction"
          type="range"
          min="0"
          max="80"
          value={cut}
          onChange={e => setCut(+e.target.value)}
        />
      </label>

      <button
        type="button"
        className="primary"
        onClick={runSimulation}
        disabled={busy}
      >
        {busy ? 'Running simulation…' : 'Run simulation'}
      </button>

      {error && <p role="alert">{error}</p>}

      {hasRun && !error && (
        <p className="muted" role="status" aria-live="polite" aria-atomic="true">
          Simulation completed: {out.length} projected result{out.length === 1 ? '' : 's'}.
        </p>
      )}
      {hasRun && !error && out.length === 0 && (
        <p className="muted">No projected results are available for this scenario.</p>
      )}
      {out.slice(0, 40).map((x, i) => (
        <p className="line" key={i}>
          {x.medicine} · {x.facility}: {x.projected_days}
          {' '}projected days <span className="tag">{x.risk}</span>
        </p>
      ))}
    </section>
  );
}

function Audit({ req }) {
  const [rows, setRows] = useState([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    req('/audit')
      .then(setRows)
      .catch(e => setError(e.message || 'Failed to load audit trail'))
      .finally(() => setLoading(false));
  }, []);

  return (
    <section className="panel">
      <h2 className="section-title">Inventory & action audit</h2>

      {error && <p role="alert">{error}</p>}

      {loading && <p className="muted" role="status">Loading audit events…</p>}
      {!error && !loading && rows.length === 0 && (
        <p className="muted">No audit events available.</p>
      )}

      {rows.map(x => (
        <p className="line" key={x.id}>
          {x.created_at} · <b>{x.actor}</b> · {x.action} ·
          {' '}{x.entity} #{x.entity_id} · {x.detail}
        </p>
      ))}
    </section>
  );
}

createRoot(document.getElementById('root')).render(<App />);
