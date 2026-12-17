import { Fragment, useEffect, useMemo, useState } from "react";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

type Param = { name: string; type: string; required: boolean; description: string; enum: string[] };
type Grant = { role: string; name: string; scope: string };
type CatalogTool = {
  name: string;
  label: string;
  group: string;
  group_label: string;
  description: string;
  data: string;
  parameters: Param[];
  permission: string;
  permission_description: string;
  risk: string;
  requires_confirmation: boolean;
  granted_roles: Grant[];
  calls_30d: number;
  reference_count: number;
  config: string;
  config_tab: string;
};
type Catalog = { usage_window_days: number; groups: Record<string, string>; tools: CatalogTool[] };

const RISK_LABEL: Record<string, string> = { low: "Thấp", medium: "Trung bình", high: "Cao", critical: "Rất cao" };
const SCOPE_LABEL: Record<string, string> = {
  self: "bản thân",
  department: "phòng ban được giao",
  all: "toàn công ty",
  any: "được phép",
};

export function ToolCatalogPanel({
  api,
  onError,
  onOpenTab,
}: {
  api: Api;
  onError: (message: string) => void;
  onOpenTab: (tab: string) => void;
}) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState("all");
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    api<Catalog>("/tool-config/catalog")
      .then(setCatalog)
      .catch((err: Error) => onError(err.message));
  }, [api, onError]);

  const tools = useMemo(() => {
    if (!catalog) return [];
    const q = query.trim().toLowerCase();
    return catalog.tools.filter(
      (tool) =>
        (group === "all" || tool.group === group) &&
        (!q || [tool.name, tool.label, tool.description, tool.permission].some((text) => text.toLowerCase().includes(q))),
    );
  }, [catalog, query, group]);

  if (!catalog) return <section className="panel"><p className="muted">Đang tải danh mục tool…</p></section>;

  const unused = catalog.tools.filter((tool) => tool.granted_roles.length === 0).length;

  return (
    <section className="panel tool-catalog">
      <div className="panel-head">
        <div>
          <h2>Danh mục tool của trợ lý</h2>
          <p className="muted">
            {catalog.tools.length} tool tích hợp sẵn. Thông tin lấy trực tiếp từ code và phân quyền đang chạy; muốn đổi ai được dùng tool,
            chỉnh quyền tương ứng trong Vai trò & quyền. Data tool do admin tạo và tool MCP có trang riêng.
            {unused > 0 && ` ${unused} tool chưa vai trò nào được dùng.`}
          </p>
        </div>
      </div>
      <div className="filters catalog-filters">
        <input placeholder="Tìm tool, quyền…" value={query} onChange={(event) => setQuery(event.target.value)} />
        <select value={group} onChange={(event) => setGroup(event.target.value)}>
          <option value="all">Tất cả nhóm</option>
          {Object.entries(catalog.groups).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </div>
      <div className="table-wrap">
        <table className="catalog-table">
          <thead>
            <tr>
              <th>Tool</th>
              <th>Nhóm</th>
              <th>Quyền cần có</th>
              <th>Rủi ro</th>
              <th>Xác nhận</th>
              <th>Vai trò được dùng</th>
              <th>Gọi {catalog.usage_window_days} ngày</th>
            </tr>
          </thead>
          <tbody>
            {tools.map((tool) => (
              <Fragment key={tool.name}>
                <tr className={open === tool.name ? "row-open" : ""} onClick={() => setOpen(open === tool.name ? null : tool.name)}>
                  <td data-label="Tool"><strong>{tool.label}</strong><small className="code-hint">{tool.name}</small></td>
                  <td data-label="Nhóm">{tool.group_label}</td>
                  <td data-label="Quyền cần có"><code>{tool.permission || "—"}</code></td>
                  <td data-label="Rủi ro"><span className={`risk-chip risk-${tool.risk || "low"}`}>{RISK_LABEL[tool.risk] ?? "—"}</span></td>
                  <td data-label="Xác nhận">{tool.requires_confirmation ? "Người gửi xác nhận" : "Không"}</td>
                  <td data-label="Vai trò được dùng">{tool.granted_roles.length ? tool.granted_roles.map((g) => g.name).join(", ") : <span className="muted">Chưa ai</span>}</td>
                  <td data-label={`Gọi ${catalog.usage_window_days} ngày`}>{tool.calls_30d}</td>
                </tr>
                {open === tool.name && (
                  <tr className="catalog-detail">
                    <td colSpan={7}>
                      <div className="catalog-detail-grid">
                        <div>
                          <h4>Tool làm gì</h4>
                          <p>{tool.description}</p>
                          {tool.data && <><h4>Dữ liệu & giới hạn</h4><p>{tool.data}</p></>}
                          {tool.permission_description && <><h4>Quyền</h4><p><code>{tool.permission}</code>: {tool.permission_description}</p></>}
                        </div>
                        <div>
                          <h4>Tham số đầu vào</h4>
                          {tool.parameters.length === 0 ? <p className="muted">Không có tham số.</p> : (
                            <ul className="param-list">
                              {tool.parameters.map((param) => (
                                <li key={param.name}>
                                  <code>{param.name}</code> <small>{param.type}{param.required ? " · bắt buộc" : ""}</small>
                                  {param.enum.length > 0 && <small> · {param.enum.join(" / ")}</small>}
                                  {param.description && <p>{param.description}</p>}
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                        <div>
                          <h4>Vai trò & phạm vi</h4>
                          {tool.granted_roles.length === 0 ? <p className="muted">Chưa vai trò nào có quyền này.</p> : (
                            <ul className="param-list">
                              {tool.granted_roles.map((g) => <li key={g.role}>{g.name}: {SCOPE_LABEL[g.scope] ?? g.scope}</li>)}
                            </ul>
                          )}
                          <h4>Tài liệu tham chiếu</h4>
                          <p>{tool.reference_count} tài liệu đã gắn.</p>
                          {tool.config && (
                            <>
                              <h4>Cấu hình liên quan</h4>
                              {tool.config_tab
                                ? <button type="button" className="secondary" onClick={() => onOpenTab(tool.config_tab)}>{tool.config} →</button>
                                : <p>{tool.config}</p>}
                            </>
                          )}
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
            {tools.length === 0 && <tr><td colSpan={7} className="muted">Không có tool khớp bộ lọc.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
