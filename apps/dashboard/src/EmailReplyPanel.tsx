import { useEffect, useState } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type ReplyHistory = { id: string; to_address: string; subject: string; status: string; error: string | null; created_at: string | null; sent_at: string | null };
type Draft = { to_address: string | null; subject: string; body: string; enabled: boolean; history: ReplyHistory[] };
type Prepared = { id: string; confirmation_hash: string; to_address: string; subject: string; body: string; expires_at: string };

const STATUS_LABELS: Record<string, string> = { pending: "chờ xác nhận", sending: "đang gửi", sent: "đã gửi", failed: "lỗi", expired: "hết hạn" };

function errorText(cause: unknown) {
  return cause instanceof Error ? cause.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
}

export function EmailReplyPanel({ api, itemId, onError, onNotice }: { api: Api; itemId: string; onError: (text: string) => void; onNotice: (text: string) => void }) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [body, setBody] = useState("");
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);

  const load = () =>
    api<Draft>(`/email-replies/draft?verification_item_id=${itemId}`)
      .then((value) => { setDraft(value); setBody(value.body); })
      .catch((cause: unknown) => onError(errorText(cause)));

  useEffect(() => { setDraft(null); setPrepared(null); setOpen(false); }, [itemId]);

  if (!open) {
    return <div className="email-reply"><button className="secondary" onClick={() => { setOpen(true); void load(); }}>Trả lời người gửi qua Gmail</button></div>;
  }
  if (!draft) return <div className="email-reply"><p className="muted">Đang tải bản nháp…</p></div>;

  return (
    <div className="email-reply">
      <h4>Trả lời người gửi</h4>
      {!draft.enabled && <p className="muted">Gửi email đang tắt. Superadmin bật bằng <code>GMAIL_SEND_ENABLED=true</code>; bạn vẫn có thể xem bản nháp.</p>}
      <p className="muted">Gửi tới: <strong>{draft.to_address ?? "địa chỉ không hợp lệ"}</strong> · Tiêu đề: {draft.subject}. Người nhận luôn là người đã gửi email gốc, trong cùng luồng thư.</p>
      {!prepared && <>
        <textarea rows={9} value={body} maxLength={5000} onChange={(event) => setBody(event.target.value)} aria-label="Nội dung email trả lời" />
        <div className="actions"><button disabled={busy || !draft.enabled || !draft.to_address || body.trim().length < 10} onClick={async () => {
          setBusy(true);
          try {
            setPrepared(await api<Prepared>("/email-replies/prepare", { method: "POST", body: JSON.stringify({ verification_item_id: itemId, body }) }));
          } catch (cause: unknown) { onError(errorText(cause)); } finally { setBusy(false); }
        }}>Xem trước</button><button className="secondary" onClick={() => setOpen(false)}>Đóng</button></div>
      </>}
      {prepared && <div className="email-preview">
        <p><strong>Kiểm tra lần cuối:</strong> email dưới đây sẽ được gửi từ hòm thư HR và không thu hồi được.</p>
        <pre className="document-preview">{`Tới: ${prepared.to_address}\nTiêu đề: ${prepared.subject}\n\n${prepared.body}`}</pre>
        <div className="actions"><button disabled={busy} onClick={async () => {
          setBusy(true);
          try {
            await api(`/email-replies/${prepared.id}/send`, { method: "POST", body: JSON.stringify({ confirmation_hash: prepared.confirmation_hash }) });
            onNotice(`Đã gửi email tới ${prepared.to_address}.`);
            setPrepared(null);
            await load();
          } catch (cause: unknown) { onError(errorText(cause)); await load(); setPrepared(null); } finally { setBusy(false); }
        }}>{busy ? "Đang gửi…" : "Xác nhận gửi"}</button><button className="secondary" disabled={busy} onClick={() => setPrepared(null)}>Sửa lại</button></div>
      </div>}
      {draft.history.length > 0 && <div className="email-history"><h5>Đã trả lời trước đây</h5><ul>{draft.history.map((entry) => <li key={entry.id}>{STATUS_LABELS[entry.status] ?? entry.status}{entry.error ? ` (${entry.error})` : ""} · {entry.sent_at ?? entry.created_at ?? ""}</li>)}</ul></div>}
    </div>
  );
}
