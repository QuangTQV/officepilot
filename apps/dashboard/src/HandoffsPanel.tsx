import { useCallback, useEffect, useState, type FormEvent } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type HandoffRecord = {
  id: string;
  status: "open" | "in_progress" | "resolved";
  category: string;
  category_label: string;
  requester: string;
  employee_code: string | null;
  platform: "telegram" | "discord";
  assigned_to_me: boolean;
  created_at: string;
  confirmed_at: string | null;
  resolved_at: string | null;
  notify_status: "none" | "pending" | "sent" | "failed" | "manual";
};

type HandoffDetail = HandoffRecord & {
  summary: string;
  transcript: { role: "user" | "assistant"; text: string }[];
  resolution: string;
};

const STATUS_LABELS: Record<HandoffRecord["status"], string> = {
  open: "Chờ HR nhận",
  in_progress: "Đang xử lý",
  resolved: "Đã trả lời",
};

const NOTIFY_LABELS: Record<HandoffRecord["notify_status"], string> = {
  none: "",
  pending: "Đang gửi trả lời",
  sent: "Đã gửi trả lời",
  failed: "Gửi trả lời thất bại, cần liên hệ trực tiếp",
  manual: "Chưa gửi được qua chat, cần liên hệ trực tiếp",
};

function formatTime(value: string | null) {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? "—"
    : new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(parsed);
}

function waitingFor(value: string) {
  const hours = Math.floor((Date.now() - new Date(value).getTime()) / 3_600_000);
  if (hours < 1) return "dưới 1 giờ";
  if (hours < 48) return `${hours} giờ`;
  return `${Math.floor(hours / 24)} ngày`;
}

function errorText(cause: unknown) {
  return cause instanceof Error ? cause.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
}

export function HandoffsPanel({
  api,
  onError,
  onNotice,
}: {
  api: Api;
  onError: (text: string) => void;
  onNotice: (text: string) => void;
}) {
  const [state, setState] = useState<"active" | "resolved">("active");
  const [items, setItems] = useState<HandoffRecord[]>([]);
  const [detail, setDetail] = useState<HandoffDetail | null>(null);
  const [reply, setReply] = useState("");
  const [notify, setNotify] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<HandoffRecord[]>(`/hr-handoffs?state=${state}`)
      .then(setItems)
      .catch((cause: unknown) => onError(errorText(cause)));
  }, [api, onError, state]);

  useEffect(load, [load]);

  const open = (id: string) => {
    api<HandoffDetail>(`/hr-handoffs/${id}`)
      .then((data) => {
        setDetail(data);
        setReply("");
        setNotify(true);
      })
      .catch((cause: unknown) => onError(errorText(cause)));
  };

  const claim = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      await api(`/hr-handoffs/${detail.id}/claim`, { method: "POST" });
      onNotice("Bạn đã nhận xử lý yêu cầu này.");
      setDetail({ ...detail, status: "in_progress", assigned_to_me: true });
      load();
    } catch (cause) {
      onError(errorText(cause));
    } finally {
      setBusy(false);
    }
  };

  const resolve = async (event: FormEvent) => {
    event.preventDefault();
    if (!detail || !reply.trim()) return;
    setBusy(true);
    try {
      await api(`/hr-handoffs/${detail.id}/resolve`, {
        method: "POST",
        body: JSON.stringify({ reply: reply.trim(), notify }),
      });
      onNotice(
        notify
          ? "Đã lưu câu trả lời. Hệ thống sẽ gửi cho nhân viên qua chat."
          : "Đã đóng yêu cầu; câu trả lời không gửi qua chat.",
      );
      setDetail(null);
      load();
    } catch (cause) {
      onError(errorText(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Yêu cầu nhân viên nhờ chuyển HR</h2>
          <p className="muted">
            Những việc trợ lý không tự giải quyết được. Nhân viên đã xác nhận chuyển; nội dung trò
            chuyện được hệ thống ghi lại, không do AI viết lại.
          </p>
        </div>
        <div className="segmented" role="tablist" aria-label="Lọc yêu cầu">
          <button
            role="tab"
            aria-selected={state === "active"}
            className={state === "active" ? "secondary active" : "secondary"}
            onClick={() => { setState("active"); setDetail(null); }}
          >
            Đang mở
          </button>
          <button
            role="tab"
            aria-selected={state === "resolved"}
            className={state === "resolved" ? "secondary active" : "secondary"}
            onClick={() => { setState("resolved"); setDetail(null); }}
          >
            Đã trả lời
          </button>
        </div>
      </div>

      {detail && (
        <div className="history-panel handoff-detail">
          <div className="panel-head">
            <div>
              <h3>{detail.category_label} · {detail.requester}{detail.employee_code ? ` (${detail.employee_code})` : ""}</h3>
              <p className="muted">
                Gửi qua {detail.platform === "telegram" ? "Telegram" : "Discord"} lúc {formatTime(detail.confirmed_at ?? detail.created_at)} · {STATUS_LABELS[detail.status]}
                {detail.status !== "resolved" && !detail.assigned_to_me && detail.status === "in_progress" ? " (người khác đang xử lý)" : ""}
              </p>
            </div>
            <button className="secondary" onClick={() => setDetail(null)}>Đóng</button>
          </div>
          <h4 className="handoff-label">Tóm tắt của trợ lý</h4>
          <p className="handoff-summary">{detail.summary}</p>
          <h4 className="handoff-label">Cuộc trò chuyện</h4>
          <div className="transcript">
            {detail.transcript.map((turn, index) => (
              <div key={index} className={`bubble ${turn.role}`}>
                <span>{turn.role === "user" ? "Nhân viên" : "Trợ lý"}</span>
                <p>{turn.text}</p>
              </div>
            ))}
            {!detail.transcript.length && <p className="muted">Không có nội dung trò chuyện.</p>}
          </div>
          {detail.status === "resolved" ? (
            <>
              <h4 className="handoff-label">Câu trả lời của HR</h4>
              <p className="handoff-summary">{detail.resolution}</p>
              {NOTIFY_LABELS[detail.notify_status] && <p className="muted">{NOTIFY_LABELS[detail.notify_status]}</p>}
            </>
          ) : (
            <form className="handoff-reply" onSubmit={resolve}>
              {detail.status === "open" && (
                <button type="button" className="secondary" disabled={busy} onClick={claim}>Nhận xử lý</button>
              )}
              <label>
                Trả lời nhân viên
                <textarea
                  rows={4}
                  maxLength={2000}
                  value={reply}
                  onChange={(e) => setReply(e.target.value)}
                  placeholder="Nội dung sẽ được gửi cho nhân viên qua chat."
                  required
                />
              </label>
              <label className="check">
                <input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
                Gửi câu trả lời cho nhân viên qua chat
              </label>
              <button className="primary" disabled={busy || !reply.trim()}>Trả lời và đóng yêu cầu</button>
            </form>
          )}
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>NHÂN VIÊN</th>
              <th>NHÓM</th>
              <th>TRẠNG THÁI</th>
              <th>{state === "active" ? "ĐÃ CHỜ" : "TRẢ LỜI LÚC"}</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td>
                  <strong>{item.requester}</strong>
                  {item.employee_code && <small className="muted"> · {item.employee_code}</small>}
                </td>
                <td>{item.category_label}</td>
                <td>
                  <span className={`status handoff-${item.status}`}>{STATUS_LABELS[item.status]}</span>
                  {item.assigned_to_me && item.status === "in_progress" && <small className="muted"> · bạn</small>}
                  {state === "resolved" && (item.notify_status === "failed" || item.notify_status === "manual") && (
                    <small className="warn-text"> · chưa gửi được</small>
                  )}
                </td>
                <td>{state === "active" ? waitingFor(item.confirmed_at ?? item.created_at) : formatTime(item.resolved_at)}</td>
                <td><button onClick={() => open(item.id)}>Mở</button></td>
              </tr>
            ))}
            {!items.length && (
              <tr>
                <td colSpan={5} className="empty">
                  {state === "active" ? "Không có yêu cầu đang chờ HR." : "Chưa có yêu cầu đã trả lời."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
