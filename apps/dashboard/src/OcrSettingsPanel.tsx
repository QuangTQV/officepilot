import { useEffect, useState, type FormEvent } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type OcrSettings = {
  enabled: boolean;
  languages: string[];
  model: string;
  dpi: number;
  max_pages: number;
  page_mode: number;
  source: "file" | "environment";
  available_models: Record<string, string[]>;
  system_languages: string[];
  page_modes: Record<string, string>;
  engine: { tesseract: boolean; poppler: boolean };
};

const LANGUAGE_LABELS: Record<string, string> = { vie: "Tiếng Việt", eng: "Tiếng Anh", chi_sim: "Tiếng Trung giản thể", jpn: "Tiếng Nhật", kor: "Tiếng Hàn", fra: "Tiếng Pháp" };
const MODEL_HINTS: Record<string, string> = { best: "chính xác nhất, chậm hơn", fast: "nhanh, kém chính xác hơn" };

function errorText(cause: unknown) {
  return cause instanceof Error ? cause.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
}

export function OcrSettingsPanel({ api, onError, onNotice }: { api: Api; onError: (text: string) => void; onNotice: (text: string) => void }) {
  const [settings, setSettings] = useState<OcrSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<OcrSettings>("/desktop/config/ocr").then(setSettings).catch((cause: unknown) => onError(errorText(cause)));
  }, [api, onError]);

  if (!settings) return null;

  const modelLanguages = settings.model === "system" ? settings.system_languages : settings.available_models[settings.model] ?? [];
  const languageChoices = Array.from(new Set([...modelLanguages, ...settings.languages]));
  const missing = settings.languages.filter((language) => !modelLanguages.includes(language));

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      const { enabled, languages, model, dpi, max_pages, page_mode } = settings;
      const saved = await api<OcrSettings>("/desktop/config/ocr", { method: "PUT", body: JSON.stringify({ enabled, languages, model, dpi, max_pages, page_mode }) });
      setSettings(saved);
      onNotice("Đã lưu cấu hình OCR trên Desktop Agent.");
    } catch (cause) {
      onError(errorText(cause));
    } finally {
      setSaving(false);
    }
  };

  const toggleLanguage = (language: string, checked: boolean) =>
    setSettings({ ...settings, languages: checked ? [...settings.languages, language] : settings.languages.filter((item) => item !== language) });

  return (
    <>
      <h2>OCR cho PDF scan và ảnh (Desktop Agent)</h2>
      <p className="muted">
        Áp dụng khi đọc trang PDF không có lớp chữ hoặc ảnh. Kết quả OCR là dữ liệu không tin cậy; HR vẫn kiểm tra trước khi dùng.
        Đường dẫn Tesseract, Poppler và thư mục model chỉ đặt bằng biến môi trường trên máy HR.
      </p>
      <p className="muted">
        Trạng thái máy HR: Tesseract {settings.engine.tesseract ? "✓ sẵn sàng" : "✗ chưa tìm thấy"} · Poppler {settings.engine.poppler ? "✓ sẵn sàng" : "✗ chưa tìm thấy"}
      </p>
      <form className="form-grid" onSubmit={save}>
        <label className="wide-field check-row">
          <input type="checkbox" style={{ width: "auto" }} checked={settings.enabled} onChange={(event) => setSettings({ ...settings, enabled: event.target.checked })} />
          Bật OCR (tắt thì trang scan được bỏ qua và ảnh bị từ chối)
        </label>
        <label>
          Bộ model
          <select value={settings.model} onChange={(event) => setSettings({ ...settings, model: event.target.value })}>
            <option value="system">Mặc định của Tesseract trên máy</option>
            {Object.entries(settings.available_models).map(([name, languages]) => (
              <option key={name} value={name}>{name}{MODEL_HINTS[name] ? ` – ${MODEL_HINTS[name]}` : ""} ({languages.join(", ")})</option>
            ))}
          </select>
        </label>
        <label>
          Bố cục trang
          <select value={settings.page_mode} onChange={(event) => setSettings({ ...settings, page_mode: Number(event.target.value) })}>
            {Object.entries(settings.page_modes).map(([mode, label]) => <option key={mode} value={mode}>{label}</option>)}
          </select>
        </label>
        <label>
          Độ phân giải khi quét PDF (DPI)
          <input type="number" min={100} max={400} step={50} value={settings.dpi} onChange={(event) => setSettings({ ...settings, dpi: Number(event.target.value) })} />
        </label>
        <label>
          Số trang OCR tối đa mỗi tệp
          <input type="number" min={1} max={50} value={settings.max_pages} onChange={(event) => setSettings({ ...settings, max_pages: Number(event.target.value) })} />
        </label>
        <fieldset className="wide-field">
          <legend>Ngôn ngữ</legend>
          <div className="weekday-options">
            {languageChoices.filter((language) => language !== "osd").map((language) => (
              <label key={language}>
                <input type="checkbox" checked={settings.languages.includes(language)} onChange={(event) => toggleLanguage(language, event.target.checked)} />
                {" "}{LANGUAGE_LABELS[language] ?? language}
              </label>
            ))}
          </div>
        </fieldset>
        {missing.length > 0 && <p className="warn-text wide-field">Bộ model đã chọn chưa có: {missing.join(", ")}. Bỏ chọn ngôn ngữ này hoặc cài thêm model.</p>}
        <p className="muted wide-field">
          Nguồn hiện tại: {settings.source === "file" ? "cấu hình Desktop Agent" : "biến môi trường"}. DPI cao hơn không phải lúc nào cũng chính xác hơn; bản scan 200 DPI thường hợp với 150 DPI.
          Thêm bộ model bằng cách đặt các tệp <code>.traineddata</code> vào một thư mục con của <code>OCR_MODELS_DIR</code> (ví dụ <code>best</code>).
        </p>
        <button className="primary" disabled={saving || settings.languages.length === 0 || missing.length > 0}>Lưu cấu hình OCR</button>
      </form>
    </>
  );
}
