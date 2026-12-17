import { useEffect, useState } from "react";
import { Icon, type IconName } from "./Icons";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;
type Component = { component: string; status: string; last_seen_at: string | null };
type Contract = { id: string; employee_name: string; contract_no: string | null; end_date: string | null; status: string };

export type WorkCounts = { verification: number | null; handoffs: number | null; attendance?: number | null };
type Quality = {
  days: number; questions: number; answered: number; failed: number;
  median_seconds: number | null; p90_seconds: number | null;
  rated_up: number; rated_down: number; satisfaction: number | null;
  handoffs: number; self_service_rate: number | null; chat_leave_requests: number; can_review: boolean;
};
type RatedDown = { job_id: string; asked_at: string; platform: string; asker: string | null; employee_code: string | null; question: string; answer: string };

const percent = (value: number | null) => (value === null ? "–" : `${Math.round(value * 100)}%`);
const seconds = (value: number | null) => (value === null ? "–" : value < 60 ? `${Math.round(value)} giây` : `${(value / 60).toFixed(1)} phút`);

const COMPONENT_LABELS: Record<string, string> = {
  core_api: "Core API",
  queue_worker: "Trợ lý (worker)",
  telegram_gateway: "Bot Telegram/Discord",
  gmail_watcher: "Gmail watcher",
  desktop_agent: "Desktop Agent",
  hr_reminders: "Nhắc việc",
  backup_worker: "Sao lưu",
};

const STATUS_LABELS: Record<string, string> = {
  healthy: "Đang chạy",
  ok: "Đang chạy",
  degraded: "Chậm",
  unavailable: "Không phản hồi",
  unknown: "Chưa rõ",
};

function daysUntil(value: string) {
  const end = new Date(`${value}T00:00:00`);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.round((end.getTime() - today.getTime()) / 86_400_000);
}

function greeting() {
  const hour = new Date().getHours();
  return hour < 11 ? "Chào buổi sáng" : hour < 14 ? "Chào buổi trưa" : hour < 18 ? "Chào buổi chiều" : "Chào buổi tối";
}

export function OverviewPanel({
  api,
  username,
  can,
  counts,
  onOpen,
}: {
  api: Api;
  username: string;
  can: (code: string) => boolean;
  counts: WorkCounts;
  onOpen: (tab: string) => void;
}) {
  const [components, setComponents] = useState<Component[] | null>(null);
  const [contracts, setContracts] = useState<Contract[] | null>(null);
  const [employees, setEmployees] = useState<number | null>(null);
  const [quality, setQuality] = useState<Quality | null>(null);
  const [ratedDown, setRatedDown] = useState<RatedDown[] | null>(null);
  const showQuality = can("system.monitor") || can("hr.handoff.manage");

  useEffect(() => {
    if (can("system.monitor")) api<Component[]>("/system/components").then(setComponents).catch(() => setComponents(null));
    if (can("hr.contract.read")) api<Contract[]>("/contracts").then(setContracts).catch(() => setContracts(null));
    api<{ total: number }>("/employees?status=active&page=1&page_size=1").then((result) => setEmployees(result.total)).catch(() => setEmployees(null));
    if (showQuality) api<Quality>("/assistant/quality?days=30").then(setQuality).catch(() => setQuality(null));
  }, [api, can, showQuality]);

  const loadRatedDown = () => api<RatedDown[]>("/assistant/feedback?days=30").then(setRatedDown).catch(() => setRatedDown([]));

  const expiring = (contracts ?? [])
    .filter((item) => item.status === "active" && item.end_date)
    .map((item) => ({ ...item, days: daysUntil(item.end_date as string) }))
    .filter((item) => item.days >= 0 && item.days <= 30)
    .sort((a, b) => a.days - b.days);

  const tasks: { icon: IconName; title: string; value: number | null; hint: string; tab: string; show: boolean; actionable: boolean }[] = [
    { icon: "inbox", title: "Đơn nghỉ chờ xác minh", value: counts.verification, hint: "Email và đơn gửi qua chat cần HR đối chiếu", tab: "verification", show: can("leave.verify.resolve"), actionable: true },
    { icon: "handoff", title: "Yêu cầu chuyển HR", value: counts.handoffs, hint: "Câu hỏi trợ lý không tự giải quyết được", tab: "handoffs", show: can("hr.handoff.manage"), actionable: true },
    { icon: "contract", title: "Hợp đồng sắp hết hạn", value: contracts ? expiring.length : null, hint: "Trong 30 ngày tới", tab: "contracts", show: can("hr.contract.read"), actionable: true },
    { icon: "users", title: "Nhân viên đang làm việc", value: employees, hint: "Hồ sơ đang hoạt động", tab: "employees", show: true, actionable: false },
  ];
  const visibleTasks = tasks.filter((task) => task.show);
  const pending = (counts.verification ?? 0) + (counts.handoffs ?? 0) + expiring.length;
  const down = (components ?? []).filter((item) => item.status === "unavailable");

  return <>
    <section className="overview-hero">
      <div>
        <h2>{greeting()}, {username}</h2>
        <p className="muted">{pending ? `Có ${pending} việc đang chờ bạn xử lý.` : "Không có việc nào đang chờ. Mọi thứ đã được xử lý."}</p>
      </div>
      {components && <span className={down.length ? "health-pill warn" : "health-pill"}><i />{down.length ? `${down.length} dịch vụ không phản hồi` : "Hệ thống hoạt động bình thường"}</span>}
    </section>

    <section className="task-grid">
      {visibleTasks.map((task) => <button key={task.title} className={`task-card${task.actionable && task.value ? " has-work" : ""}`} onClick={() => onOpen(task.tab)}>
        <span className="task-icon"><Icon name={task.icon} size={20} /></span>
        <span className="task-body"><strong>{task.value ?? "–"}</strong><span className="task-title">{task.title}</span><small>{task.hint}</small></span>
      </button>)}
    </section>

    {quality && <section className="panel quality-panel">
      <div className="panel-head"><div><h2>Chất lượng trợ lý</h2><p className="muted">{quality.days} ngày gần nhất, tính trên các câu hỏi qua Telegram/Discord.</p></div></div>
      <div className="quality-grid">
        <div className="quality-stat"><strong>{quality.questions}</strong><span>Câu hỏi</span><small>{quality.failed ? `${quality.failed} lỗi hệ thống` : "Không có lỗi hệ thống"}</small></div>
        <div className="quality-stat"><strong>{percent(quality.self_service_rate)}</strong><span>Tự giải quyết</span><small>{quality.handoffs} yêu cầu chuyển HR</small></div>
        <div className="quality-stat"><strong>{percent(quality.satisfaction)}</strong><span>Hài lòng</span><small>👍 {quality.rated_up} · 👎 {quality.rated_down}</small></div>
        <div className="quality-stat"><strong>{seconds(quality.median_seconds)}</strong><span>Thời gian trả lời</span><small>{quality.p90_seconds === null ? "Chưa có dữ liệu" : `9/10 câu dưới ${seconds(quality.p90_seconds)}`}</small></div>
        <div className="quality-stat"><strong>{quality.chat_leave_requests}</strong><span>Đơn nghỉ qua chat</span><small>Đã được nhân viên xác nhận</small></div>
      </div>
      {quality.can_review && quality.rated_down > 0 && (ratedDown === null
        ? <button className="secondary" onClick={loadRatedDown}>Xem {quality.rated_down} câu trả lời bị đánh giá 👎</button>
        : <><h3 className="rated-down-title">Câu trả lời bị đánh giá 👎 — xem lại để bổ sung tài liệu hoặc chuyển HR</h3><ul className="rated-down-list">{ratedDown.map((item) => <li key={item.job_id}>
            <div className="rated-down-meta"><strong>{item.asker ?? "Không rõ người hỏi"}</strong>{item.employee_code && <small>{item.employee_code}</small>}<small>{new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(new Date(item.asked_at))}</small></div>
            <p className="rated-q">{item.question}</p>
            <details><summary>Câu trả lời của trợ lý</summary><p className="rated-a">{item.answer}</p></details>
          </li>)}{!ratedDown.length && <li className="muted">Không còn câu trả lời nào bị đánh giá 👎.</li>}</ul></>)}
    </section>}

    <div className="overview-columns">
      {can("hr.contract.read") && <section className="panel">
        <div className="panel-head"><div><h2>Hợp đồng sắp hết hạn</h2><p className="muted">Các hợp đồng còn hiệu lực kết thúc trong 30 ngày tới.</p></div></div>
        {expiring.length ? <ul className="soon-list">{expiring.slice(0, 8).map((item) => <li key={item.id}>
          <span><strong>{item.employee_name}</strong><small>{item.contract_no ?? "Chưa có số hợp đồng"}</small></span>
          <span className={item.days <= 7 ? "due urgent" : "due"}>{item.days === 0 ? "Hôm nay" : `Còn ${item.days} ngày`}</span>
        </li>)}</ul> : <div className="empty-state"><Icon name="calendar" size={22} /><p>Không có hợp đồng nào sắp hết hạn.</p></div>}
      </section>}
      {components && <section className="panel">
        <div className="panel-head"><div><h2>Tình trạng hệ thống</h2><p className="muted">Theo nhịp báo hoạt động của từng thành phần.</p></div><button className="secondary" onClick={() => onOpen("operations")}>Chi tiết</button></div>
        <ul className="health-list">{components.map((item) => <li key={item.component}>
          <span className={`dot ${item.status}`} />
          <span>{COMPONENT_LABELS[item.component] ?? item.component.replaceAll("_", " ")}</span>
          <small>{STATUS_LABELS[item.status] ?? item.status}</small>
        </li>)}{!components.length && <li className="muted">Chưa có thành phần nào gửi nhịp hoạt động.</li>}</ul>
      </section>}
    </div>
  </>;
}
