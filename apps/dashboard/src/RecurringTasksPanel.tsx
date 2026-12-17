import { useCallback, useEffect, useState, type FormEvent } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type Frequency = "daily" | "weekly" | "monthly" | "lunar_monthly" | "on_demand";

type Task = {
  id: string;
  title: string;
  category: "hanh_chinh" | "nhan_su" | "khac";
  category_label: string;
  frequency: Frequency;
  weekday: number | null;
  month_day: number | null;
  lunar_days: number[] | null;
  lead_days: number;
  note: string | null;
  active: boolean;
  rule: string;
  due_today: boolean;
  due_for: string | null;
};

type TaskList = { date: string; lunar: { day: number; month: number; leap: boolean }; items: Task[] };

type Draft = {
  id?: string;
  title: string;
  category: Task["category"];
  frequency: Frequency;
  weekday: number;
  month_day: number;
  lunar_days: string;
  lead_days: number;
  note: string;
  active: boolean;
};

const EMPTY: Draft = {
  title: "",
  category: "hanh_chinh",
  frequency: "monthly",
  weekday: 0,
  month_day: 1,
  lunar_days: "1, 15",
  lead_days: 0,
  note: "",
  active: true,
};

const FREQUENCY_LABELS: Record<Frequency, string> = {
  daily: "Hằng ngày",
  weekly: "Hằng tuần",
  monthly: "Hằng tháng",
  lunar_monthly: "Theo âm lịch",
  on_demand: "Khi phát sinh (không nhắc)",
};

const WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"];

function errorText(cause: unknown) {
  return cause instanceof Error ? cause.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
}

function shortDate(value: string) {
  const [year, month, day] = value.split("-");
  return `${day}/${month}/${year}`;
}

function toDraft(task: Task): Draft {
  return {
    id: task.id,
    title: task.title,
    category: task.category,
    frequency: task.frequency,
    weekday: task.weekday ?? 0,
    month_day: task.month_day ?? 1,
    lunar_days: (task.lunar_days ?? [1, 15]).join(", "),
    lead_days: task.lead_days,
    note: task.note ?? "",
    active: task.active,
  };
}

export function RecurringTasksPanel({
  api,
  onError,
  onNotice,
}: {
  api: Api;
  onError: (text: string) => void;
  onNotice: (text: string) => void;
}) {
  const [data, setData] = useState<TaskList | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [filter, setFilter] = useState<"today" | "all">("today");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<TaskList>("/recurring-tasks")
      .then(setData)
      .catch((cause: unknown) => onError(errorText(cause)));
  }, [api, onError]);

  useEffect(load, [load]);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!draft) return;
    setBusy(true);
    try {
      const body = {
        title: draft.title,
        category: draft.category,
        frequency: draft.frequency,
        weekday: draft.frequency === "weekly" ? draft.weekday : null,
        month_day: draft.frequency === "monthly" ? draft.month_day : null,
        lunar_days:
          draft.frequency === "lunar_monthly"
            ? draft.lunar_days.split(/[,\s]+/).filter(Boolean).map(Number)
            : null,
        lead_days: draft.lead_days,
        note: draft.note.trim() || null,
        active: draft.active,
      };
      await api(draft.id ? `/recurring-tasks/${draft.id}` : "/recurring-tasks", {
        method: draft.id ? "PUT" : "POST",
        body: JSON.stringify(body),
      });
      onNotice(draft.id ? "Đã lưu thay đổi." : "Đã thêm việc định kỳ.");
      setDraft(null);
      load();
    } catch (cause) {
      onError(errorText(cause));
    } finally {
      setBusy(false);
    }
  };

  const items = data?.items ?? [];
  const today = items.filter((task) => task.due_today);
  const shown = filter === "today" ? today : items;
  const lunar = data?.lunar;

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Việc định kỳ HCNS</h2>
          <p className="muted">
            {data ? `Hôm nay ${shortDate(data.date)}` : "Đang tải…"}
            {lunar ? ` · âm lịch ${lunar.day}/${lunar.month}${lunar.leap ? " (nhuận)" : ""}` : ""}
            {" · "}Việc đến hạn được nhắc trong tin nhắn buổi sáng qua Executive Bot.
          </p>
        </div>
        <div className="attendance-filters">
          <div className="segmented" role="tablist" aria-label="Lọc việc">
            <button role="tab" aria-selected={filter === "today"} className={filter === "today" ? "secondary active" : "secondary"} onClick={() => setFilter("today")}>
              Hôm nay ({today.length})
            </button>
            <button role="tab" aria-selected={filter === "all"} className={filter === "all" ? "secondary active" : "secondary"} onClick={() => setFilter("all")}>
              Tất cả ({items.length})
            </button>
          </div>
          <button className="primary" onClick={() => setDraft({ ...EMPTY })}>Thêm việc</button>
        </div>
      </div>

      {draft && (
        <form className="history-panel recurring-form" onSubmit={save}>
          <h3>{draft.id ? "Sửa việc định kỳ" : "Thêm việc định kỳ"}</h3>
          <label className="wide">
            Công việc
            <input required minLength={2} maxLength={300} value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
          </label>
          <label>
            Nhóm
            <select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value as Task["category"] })}>
              <option value="hanh_chinh">Hành chính</option>
              <option value="nhan_su">Nhân sự</option>
              <option value="khac">Khác</option>
            </select>
          </label>
          <label>
            Lặp lại
            <select value={draft.frequency} onChange={(e) => setDraft({ ...draft, frequency: e.target.value as Frequency })}>
              {Object.entries(FREQUENCY_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {draft.frequency === "weekly" && (
            <label>
              Thứ
              <select value={draft.weekday} onChange={(e) => setDraft({ ...draft, weekday: Number(e.target.value) })}>
                {WEEKDAYS.map((name, index) => <option key={name} value={index}>{name}</option>)}
              </select>
            </label>
          )}
          {draft.frequency === "monthly" && (
            <label>
              Ngày trong tháng
              <select value={draft.month_day} onChange={(e) => setDraft({ ...draft, month_day: Number(e.target.value) })}>
                {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => <option key={d} value={d}>Ngày {d}</option>)}
                <option value={-1}>Ngày cuối tháng</option>
              </select>
            </label>
          )}
          {draft.frequency === "lunar_monthly" && (
            <label>
              Ngày âm lịch
              <input value={draft.lunar_days} onChange={(e) => setDraft({ ...draft, lunar_days: e.target.value })} placeholder="1, 15" />
            </label>
          )}
          {!["daily", "on_demand"].includes(draft.frequency) && (
            <label>
              Nhắc trước
              <select value={draft.lead_days} onChange={(e) => setDraft({ ...draft, lead_days: Number(e.target.value) })}>
                {[0, 1, 2, 3, 5, 7].map((d) => <option key={d} value={d}>{d === 0 ? "Đúng ngày" : `${d} ngày`}</option>)}
              </select>
            </label>
          )}
          <label className="wide">
            Ghi chú
            <textarea rows={2} maxLength={1000} value={draft.note} onChange={(e) => setDraft({ ...draft, note: e.target.value })} />
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={draft.active} onChange={(e) => setDraft({ ...draft, active: e.target.checked })} />
            Đang dùng (bỏ chọn để tạm dừng nhắc)
          </label>
          <div className="actions">
            <button type="button" className="secondary" onClick={() => setDraft(null)}>Hủy</button>
            <button className="primary" disabled={busy}>{busy ? "Đang lưu…" : "Lưu"}</button>
          </div>
        </form>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Công việc</th>
              <th>Lịch</th>
              <th>Nhóm</th>
              <th>Ghi chú</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {shown.map((task) => (
              <tr key={task.id} className={task.active ? "" : "row-muted"}>
                <td data-label="Công việc">
                  <strong>{task.title}</strong>
                  {task.due_today && task.due_for && task.due_for !== data?.date && <span className="muted"> · cho {shortDate(task.due_for)}</span>}
                  {!task.active && <span className="muted"> · tạm dừng</span>}
                </td>
                <td data-label="Lịch">{task.rule}</td>
                <td data-label="Nhóm"><span className="reason-chip">{task.category_label}</span></td>
                <td data-label="Ghi chú">{task.note || <span className="muted">—</span>}</td>
                <td data-label=""><button className="secondary" onClick={() => setDraft(toDraft(task))}>Sửa</button></td>
              </tr>
            ))}
            {!shown.length && (
              <tr>
                <td colSpan={5} className="muted">
                  {filter === "today"
                    ? "Hôm nay không có việc định kỳ nào đến hạn."
                    : "Chưa có việc định kỳ. Bấm “Thêm việc” hoặc nhập từ file Excel bằng scripts/import_recurring_tasks.py."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
