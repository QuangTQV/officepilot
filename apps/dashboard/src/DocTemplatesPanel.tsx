import { useCallback, useEffect, useState, type FormEvent } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type Template = {
  id: string;
  code: string;
  name: string;
  category: string;
  version: number;
  relative_path: string;
  required_placeholders: string[];
  requester_fields: string[];
  field_labels: Record<string, string>;
  is_active: boolean;
  audience: "self" | "hr";
  description: string | null;
};

type Generated = {
  id: string;
  template_id: string;
  output_docx_path: string;
  preview_pdf_path: string | null;
  created_at: string;
};

type Upload = {
  code: string;
  name: string;
  category: string;
  audience: "self" | "hr";
  description: string;
  file: File | null;
};

const EMPTY: Upload = { code: "", name: "", category: "other", audience: "hr", description: "", file: null };

const CATEGORY_LABELS: Record<string, string> = {
  contract: "Hợp đồng",
  handover: "Bàn giao",
  decision: "Quyết định",
  parking: "Gửi xe",
  other: "Khác",
};

const AUTO_FIELDS = new Set([
  "today", "today_day", "today_month", "today_year", "employee_code", "full_name", "dob", "position",
  "department", "work_email", "phone", "national_id", "permanent_address", "company_code",
  "company_name", "company_tax_code", "company_legal_rep", "company_address",
]);

function fileName(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

export function DocTemplatesPanel({ api, onError, onNotice }: { api: Api; onError: (m: string) => void; onNotice: (m: string) => void }) {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [generated, setGenerated] = useState<Generated[]>([]);
  const [upload, setUpload] = useState<Upload | null>(null);
  const [labels, setLabels] = useState<{ id: string; values: Record<string, string> } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [rows, docs] = await Promise.all([
        api<Template[]>("/doc-templates"),
        api<Generated[]>("/doc-templates/generated"),
      ]);
      setTemplates(rows);
      setGenerated(docs);
    } catch (error) {
      onError(error instanceof Error ? error.message : "Không tải được mẫu giấy tờ.");
    }
  }, [api, onError]);

  useEffect(() => { void load(); }, [load]);

  async function submitUpload(event: FormEvent) {
    event.preventDefault();
    if (!upload?.file) return;
    setBusy(true);
    try {
      const body = new FormData();
      body.set("file", upload.file);
      body.set("code", upload.code.trim());
      body.set("name", upload.name.trim());
      body.set("category", upload.category);
      body.set("audience", upload.audience);
      body.set("description", upload.description.trim());
      const row = await api<Template>("/doc-templates/upload", { method: "POST", body });
      setUpload(null);
      onNotice(`Đã thêm mẫu ${row.name} (phiên bản ${row.version}). Hãy đặt nhãn cho các trường cần hỏi.`);
      await load();
      setLabels({ id: row.id, values: { ...row.field_labels } });
    } catch (error) {
      onError(error instanceof Error ? error.message : "Không tải được mẫu lên.");
    } finally {
      setBusy(false);
    }
  }

  async function patch(id: string, body: Record<string, unknown>, notice: string) {
    setBusy(true);
    try {
      await api<Template>(`/doc-templates/${id}`, { method: "PATCH", body: JSON.stringify(body) });
      onNotice(notice);
      await load();
    } catch (error) {
      onError(error instanceof Error ? error.message : "Không lưu được thay đổi.");
    } finally {
      setBusy(false);
    }
  }

  const byId = new Map(templates.map((row) => [row.id, row]));
  const editing = labels ? byId.get(labels.id) : undefined;

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Mẫu giấy tờ Word</h2>
          <p className="muted">
            Trợ lý dùng các mẫu đang bật để soạn giấy tờ qua chat. Trong file Word, viết trường cần điền dạng {"{{ ten_truong }}"} (chữ thường không dấu).
            Các trường hồ sơ như {"{{ full_name }}"}, {"{{ position }}"}, {"{{ department }}"}, {"{{ today }}"} được điền tự động; trường khác trợ lý hỏi người yêu cầu.
          </p>
        </div>
        <button className="primary" onClick={() => setUpload({ ...EMPTY })}>Thêm mẫu</button>
      </div>

      {upload && (
        <form className="history-panel recurring-form" onSubmit={submitUpload}>
          <h3>Thêm mẫu giấy tờ</h3>
          <label>
            Mã mẫu
            <input required minLength={2} maxLength={80} pattern="[A-Za-z0-9_\-]+" placeholder="DON_NGHI_VIEC" value={upload.code} onChange={(e) => setUpload({ ...upload, code: e.target.value })} />
          </label>
          <label>
            Tên hiển thị
            <input required minLength={2} maxLength={200} value={upload.name} onChange={(e) => setUpload({ ...upload, name: e.target.value })} />
          </label>
          <label>
            Loại
            <select value={upload.category} onChange={(e) => setUpload({ ...upload, category: e.target.value })}>
              {Object.entries(CATEGORY_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label>
            Ai được yêu cầu
            <select value={upload.audience} onChange={(e) => setUpload({ ...upload, audience: e.target.value as Upload["audience"] })}>
              <option value="self">Mọi nhân viên, cho chính mình</option>
              <option value="hr">Chỉ HR / quản lý soạn cho nhân viên</option>
            </select>
          </label>
          <label className="wide">
            Mô tả ngắn (giúp trợ lý chọn đúng mẫu)
            <input maxLength={1000} value={upload.description} onChange={(e) => setUpload({ ...upload, description: e.target.value })} />
          </label>
          <label className="wide">
            Tệp .docx
            <input type="file" required accept=".docx" onChange={(e) => setUpload({ ...upload, file: e.target.files?.[0] ?? null })} />
          </label>
          <div className="actions">
            <button type="button" className="secondary" onClick={() => setUpload(null)}>Hủy</button>
            <button className="primary" disabled={busy}>{busy ? "Đang tải…" : "Tải lên"}</button>
          </div>
        </form>
      )}

      {labels && editing && (
        <form
          className="history-panel recurring-form"
          onSubmit={(e) => {
            e.preventDefault();
            void patch(editing.id, { field_labels: labels.values }, "Đã lưu nhãn trường.").then(() => setLabels(null));
          }}
        >
          <h3>Nhãn trường – {editing.name}</h3>
          {editing.requester_fields.length === 0 && <p className="muted wide">Mẫu này chỉ dùng trường hồ sơ; không cần hỏi thêm.</p>}
          {editing.requester_fields.map((name) => (
            <label key={name}>
              <code>{name}</code>
              <input maxLength={120} placeholder="Câu hỏi/nhãn tiếng Việt" value={labels.values[name] ?? ""} onChange={(e) => setLabels({ ...labels, values: { ...labels.values, [name]: e.target.value } })} />
            </label>
          ))}
          <div className="actions">
            <button type="button" className="secondary" onClick={() => setLabels(null)}>Đóng</button>
            <button className="primary" disabled={busy}>Lưu nhãn</button>
          </div>
        </form>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Mẫu</th>
              <th>Ai yêu cầu</th>
              <th>Trường hỏi người yêu cầu</th>
              <th>Trạng thái</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {templates.map((row) => (
              <tr key={row.id} className={row.is_active ? "" : "row-muted"}>
                <td data-label="Mẫu">
                  <strong>{row.name}</strong>
                  <div className="muted">{row.code} · v{row.version} · {CATEGORY_LABELS[row.category] ?? row.category}</div>
                  {row.description && <div className="muted">{row.description}</div>}
                </td>
                <td data-label="Ai yêu cầu">{row.audience === "self" ? "Nhân viên (cho mình)" : "HR / quản lý"}</td>
                <td data-label="Trường hỏi">
                  {row.requester_fields.length
                    ? row.requester_fields.map((name) => <span key={name} className="reason-chip">{row.field_labels[name] || name}</span>)
                    : <span className="muted">Không</span>}
                  <div className="muted">Tự điền: {row.required_placeholders.filter((n) => AUTO_FIELDS.has(n)).join(", ") || "—"}</div>
                </td>
                <td data-label="Trạng thái">{row.is_active ? "Đang dùng" : "Tắt"}</td>
                <td data-label="">
                  <div className="actions">
                    <button className="secondary" onClick={() => setLabels({ id: row.id, values: { ...row.field_labels } })}>Nhãn</button>
                    <button className="secondary" disabled={busy} onClick={() => void patch(row.id, { is_active: !row.is_active }, row.is_active ? "Đã tắt mẫu." : "Đã bật mẫu.")}>
                      {row.is_active ? "Tắt" : "Bật"}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
            {!templates.length && (
              <tr><td colSpan={5} className="muted">Chưa có mẫu. Bấm “Thêm mẫu” để tải file .docx.</td></tr>
            )}
          </tbody>
        </table>
      </div>

      <h3 className="section-title">Giấy tờ đã soạn gần đây</h3>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Thời gian</th><th>Mẫu</th><th>Tệp trên máy HR</th></tr></thead>
          <tbody>
            {generated.slice(0, 50).map((doc) => (
              <tr key={doc.id}>
                <td data-label="Thời gian">{new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(new Date(doc.created_at))}</td>
                <td data-label="Mẫu">{byId.get(doc.template_id)?.name ?? "—"}</td>
                <td data-label="Tệp">{fileName(doc.preview_pdf_path ?? doc.output_docx_path)}</td>
              </tr>
            ))}
            {!generated.length && <tr><td colSpan={3} className="muted">Chưa có giấy tờ nào được soạn.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
