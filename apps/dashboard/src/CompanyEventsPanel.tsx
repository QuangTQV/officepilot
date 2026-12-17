import { useCallback, useEffect, useState, type FormEvent } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type Kind = "holiday" | "event" | "notice";

type CompanyEvent = {
  id: string;
  title: string;
  kind: Kind;
  kind_label: string;
  start_date: string;
  end_date: string;
  details: string | null;
  is_day_off: boolean;
  department_id: string | null;
  department_name: string | null;
  announced_count: number;
  cancelled_at: string | null;
};

type Department = { id: string; name: string };

type Draft = {
  title: string;
  kind: Kind;
  start_date: string;
  end_date: string;
  details: string;
  is_day_off: boolean;
  notify: boolean;
  department_id: string;
};

const EMPTY: Draft = { title: "", kind: "holiday", start_date: "", end_date: "", details: "", is_day_off: true, notify: true, department_id: "" };

function shortDate(iso: string): string {
  const [y, m, d] = iso.split("-");
  return `${d}/${m}/${y}`;
}

function dateRange(event: CompanyEvent): string {
  return event.start_date === event.end_date ? shortDate(event.start_date) : `${shortDate(event.start_date)} – ${shortDate(event.end_date)}`;
}

export function CompanyEventsPanel({ api, onError, onNotice }: { api: Api; onError: (m: string) => void; onNotice: (m: string) => void }) {
  const [events, setEvents] = useState<CompanyEvent[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [rows, depts] = await Promise.all([api<CompanyEvent[]>("/company-events"), api<Department[]>("/departments")]);
      setEvents(rows);
      setDepartments(depts);
    } catch (error) {
      onError(error instanceof Error ? error.message : "Không tải được sự kiện.");
    }
  }, [api, onError]);

  useEffect(() => { void load(); }, [load]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    if (draft.notify && !window.confirm("Gửi tin này cho nhân viên đã liên kết chat trong phạm vi của bạn?")) return;
    setBusy(true);
    try {
      const saved = await api<CompanyEvent>("/company-events", {
        method: "POST",
        body: JSON.stringify({
          title: draft.title.trim(),
          kind: draft.kind,
          start_date: draft.start_date,
          end_date: draft.end_date || null,
          details: draft.details.trim() || null,
          is_day_off: draft.is_day_off,
          notify: draft.notify,
          department_id: draft.department_id || null,
        }),
      });
      setDraft(null);
      onNotice(saved.announced_count ? `Đã lưu và xếp lịch gửi cho ${saved.announced_count} người.` : "Đã lưu sự kiện.");
      await load();
    } catch (error) {
      onError(error instanceof Error ? error.message : "Không lưu được sự kiện.");
    } finally {
      setBusy(false);
    }
  }

  async function cancel(item: CompanyEvent) {
    if (!window.confirm(`Hủy "${item.title}"? Tin đã gửi không thu hồi được; ngày nghỉ (nếu có) sẽ lại tính là ngày công.`)) return;
    setBusy(true);
    try {
      await api<CompanyEvent>(`/company-events/${item.id}/cancel`, { method: "POST" });
      onNotice("Đã hủy sự kiện.");
      await load();
    } catch (error) {
      onError(error instanceof Error ? error.message : "Không hủy được sự kiện.");
    } finally {
      setBusy(false);
    }
  }

  const today = new Date().toISOString().slice(0, 10);
  const upcoming = events.filter((e) => e.end_date >= today);
  const past = events.filter((e) => e.end_date < today).reverse();

  const row = (item: CompanyEvent) => (
    <tr key={item.id} className={item.cancelled_at ? "row-muted" : ""}>
      <td data-label="Sự kiện">
        <strong>{item.title}</strong>
        {item.details && <div className="muted">{item.details.length > 140 ? `${item.details.slice(0, 140)}…` : item.details}</div>}
        {item.cancelled_at && <span className="muted"> · đã hủy</span>}
      </td>
      <td data-label="Thời gian">{dateRange(item)}</td>
      <td data-label="Loại"><span className="reason-chip">{item.kind_label}</span>{item.is_day_off && <span className="reason-chip">Nghỉ</span>}</td>
      <td data-label="Phạm vi">{item.department_name ?? "Toàn công ty"}</td>
      <td data-label="Đã gửi">{item.announced_count ? `${item.announced_count} người` : <span className="muted">Không gửi</span>}</td>
      <td data-label="">{!item.cancelled_at && <button className="secondary" disabled={busy} onClick={() => void cancel(item)}>Hủy</button>}</td>
    </tr>
  );

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Sự kiện & nghỉ lễ</h2>
          <p className="muted">
            Nghỉ lễ, sự kiện, thông báo của công ty được lưu để nhân viên hỏi lại trợ lý. Ngày nghỉ của cả công ty không tính ngày công khi đếm nghỉ phép.
            HR cũng có thể nhắn trợ lý, ví dụ “Thông báo nghỉ Tết từ 14/02 đến 22/02/2027”.
          </p>
        </div>
        <button className="primary" onClick={() => setDraft({ ...EMPTY })}>Thêm sự kiện</button>
      </div>

      {draft && (
        <form className="history-panel recurring-form" onSubmit={save}>
          <h3>Thêm sự kiện</h3>
          <label className="wide">
            Tiêu đề
            <input required minLength={3} maxLength={200} value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} placeholder="Nghỉ Tết Nguyên đán 2027" />
          </label>
          <label>
            Loại
            <select value={draft.kind} onChange={(e) => { const kind = e.target.value as Kind; setDraft({ ...draft, kind, is_day_off: kind === "holiday" ? true : draft.is_day_off }); }}>
              <option value="holiday">Nghỉ lễ</option>
              <option value="event">Sự kiện</option>
              <option value="notice">Thông báo</option>
            </select>
          </label>
          <label>
            Từ ngày
            <input type="date" required value={draft.start_date} onChange={(e) => setDraft({ ...draft, start_date: e.target.value })} />
          </label>
          <label>
            Đến ngày (bỏ trống nếu 1 ngày)
            <input type="date" min={draft.start_date || undefined} value={draft.end_date} onChange={(e) => setDraft({ ...draft, end_date: e.target.value })} />
          </label>
          <label>
            Phạm vi
            <select value={draft.department_id} disabled={draft.is_day_off} onChange={(e) => setDraft({ ...draft, department_id: e.target.value })}>
              <option value="">Toàn công ty</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </label>
          <label className="wide">
            Nội dung chi tiết
            <textarea rows={3} maxLength={2000} value={draft.details} onChange={(e) => setDraft({ ...draft, details: e.target.value })} />
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={draft.is_day_off} onChange={(e) => setDraft({ ...draft, is_day_off: e.target.checked, department_id: e.target.checked ? "" : draft.department_id })} />
            Công ty nghỉ những ngày này (không tính ngày công)
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={draft.notify} onChange={(e) => setDraft({ ...draft, notify: e.target.checked })} />
            Gửi tin cho nhân viên đã liên kết Telegram/Discord
          </label>
          <div className="actions">
            <button type="button" className="secondary" onClick={() => setDraft(null)}>Hủy</button>
            <button className="primary" disabled={busy}>{busy ? "Đang lưu…" : "Lưu"}</button>
          </div>
        </form>
      )}

      <div className="table-wrap">
        <table>
          <thead><tr><th>Sự kiện</th><th>Thời gian</th><th>Loại</th><th>Phạm vi</th><th>Đã gửi</th><th /></tr></thead>
          <tbody>
            {upcoming.map(row)}
            {!upcoming.length && <tr><td colSpan={6} className="muted">Chưa có sự kiện sắp tới.</td></tr>}
          </tbody>
        </table>
      </div>

      {past.length > 0 && (
        <>
          <h3 className="section-title">Đã diễn ra</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Sự kiện</th><th>Thời gian</th><th>Loại</th><th>Phạm vi</th><th>Đã gửi</th><th /></tr></thead>
              <tbody>{past.slice(0, 50).map(row)}</tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
