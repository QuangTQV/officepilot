import { useCallback, useEffect, useState } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type AttendanceItem = {
  id: string;
  employee_code: string;
  employee_name: string;
  date: string;
  type: "late" | "early_leave" | "absent" | "wfh";
  type_label: string;
  minutes: number | null;
  session_label: string;
  reason: string | null;
  summary: string;
  status: "logged" | "acknowledged";
  status_label: string;
  source_channel: string;
  hr_note: string | null;
};

type SummaryRow = {
  employee_code: string;
  employee_name: string;
  late: number;
  early_leave: number;
  absent: number;
  wfh: number;
  late_minutes: number;
};

type AttendanceResponse = {
  month: string;
  items: AttendanceItem[];
  summary: SummaryRow[];
  can_acknowledge: boolean;
};

function currentMonth() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function errorText(cause: unknown) {
  return cause instanceof Error ? cause.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
}

function shortDate(value: string) {
  const [year, month, day] = value.split("-");
  return `${day}/${month}/${year}`;
}

export function AttendancePanel({
  api,
  onError,
  onNotice,
}: {
  api: Api;
  onError: (text: string) => void;
  onNotice: (text: string) => void;
}) {
  const [month, setMonth] = useState(currentMonth);
  const [state, setState] = useState<"pending" | "all">("pending");
  const [data, setData] = useState<AttendanceResponse | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => {
    api<AttendanceResponse>(`/attendance?month=${month}&state=${state}`)
      .then(setData)
      .catch((cause: unknown) => onError(errorText(cause)));
  }, [api, month, onError, state]);

  useEffect(load, [load]);

  const acknowledge = async (item: AttendanceItem) => {
    const note = window.prompt(`Ghi chú cho "${item.summary}" (có thể bỏ trống):`, "");
    if (note === null) return;
    setBusy(item.id);
    try {
      await api(`/attendance/${item.id}/acknowledge`, {
        method: "POST",
        body: JSON.stringify({ note: note.trim() || null }),
      });
      onNotice(`Đã đánh dấu HR đã xem: ${item.employee_name}, ${item.summary}.`);
      load();
    } catch (cause) {
      onError(errorText(cause));
    } finally {
      setBusy(null);
    }
  };

  const items = data?.items ?? [];
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Đi muộn, về sớm, vắng mặt</h2>
          <p className="muted">
            Nhân viên báo qua chat và tự xác nhận. HR xem tại đây; số công và mức phạt vẫn do HR
            chốt theo quy định chấm công.
          </p>
        </div>
        <div className="attendance-filters">
          <label>
            Tháng
            <input type="month" value={month} onChange={(event) => event.target.value && setMonth(event.target.value)} />
          </label>
          <div className="segmented" role="tablist" aria-label="Lọc bản ghi">
            <button role="tab" aria-selected={state === "pending"} className={state === "pending" ? "secondary active" : "secondary"} onClick={() => setState("pending")}>
              Chờ HR xem
            </button>
            <button role="tab" aria-selected={state === "all"} className={state === "all" ? "secondary active" : "secondary"} onClick={() => setState("all")}>
              Cả tháng
            </button>
          </div>
        </div>
      </div>

      {state === "all" && data && data.summary.length > 0 && (
        <div className="table-wrap">
          <table className="attendance-summary">
            <thead>
              <tr>
                <th>Nhân viên</th>
                <th>Đi muộn</th>
                <th>Tổng phút muộn</th>
                <th>Về sớm</th>
                <th>Vắng mặt</th>
                <th>Làm từ xa</th>
              </tr>
            </thead>
            <tbody>
              {data.summary.map((row) => (
                <tr key={row.employee_code}>
                  <td data-label="Nhân viên"><strong>{row.employee_name}</strong><span className="muted"> · {row.employee_code}</span></td>
                  <td data-label="Đi muộn">{row.late}</td>
                  <td data-label="Tổng phút muộn">{row.late_minutes || "—"}</td>
                  <td data-label="Về sớm">{row.early_leave}</td>
                  <td data-label="Vắng mặt">{row.absent}</td>
                  <td data-label="Làm từ xa">{row.wfh}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Ngày</th>
              <th>Nhân viên</th>
              <th>Nội dung</th>
              <th>Lý do</th>
              <th>Trạng thái</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td data-label="Ngày">{shortDate(item.date)}</td>
                <td data-label="Nhân viên"><strong>{item.employee_name}</strong><span className="muted"> · {item.employee_code}</span></td>
                <td data-label="Nội dung"><span className={`reason-chip attendance-${item.type}`}>{item.type_label}</span> {item.minutes ? `${item.minutes} phút` : item.type === "absent" || item.type === "wfh" ? item.session_label : ""}</td>
                <td data-label="Lý do">{item.reason || <span className="muted">—</span>}{item.hr_note && <span className="muted"> · HR: {item.hr_note}</span>}</td>
                <td data-label="Trạng thái">{item.status_label}</td>
                <td data-label="">
                  {item.status === "logged" && data?.can_acknowledge && (
                    <button className="secondary" disabled={busy === item.id} onClick={() => acknowledge(item)}>
                      {busy === item.id ? "Đang lưu…" : "Đã xem"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {!items.length && (
              <tr>
                <td colSpan={6} className="muted">
                  {state === "pending" ? "Không có bản ghi nào chờ HR xem trong tháng này." : "Chưa có bản ghi nào trong tháng này."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
