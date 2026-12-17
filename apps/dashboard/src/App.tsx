import { FormEvent, useCallback, useEffect, useState } from "react";

type CurrentUser = { id: string; username: string; role: string | null; csrf_token: string };
type Employee = {
  id: string;
  employee_code: string;
  full_name: string;
  work_email: string | null;
  phone: string | null;
  position: string | null;
  department_id: string | null;
  manager_id: string | null;
  hire_date: string | null;
  termination_date: string | null;
  status: string;
};
type EmployeeHistory = {
  field_name: string;
  old_value: string | null;
  new_value: string | null;
  changed_by: string;
  changed_by_username: string | null;
  changed_at: string;
};
type EmployeeDetail = Employee & {
  dob: string | null;
  gender: string | null;
  personal_email: string | null;
  national_id: string | null;
  address: string | null;
  notes: string | null;
};
type EmployeeContract = {
  id: string; contract_no: string; contract_type: string; start_date: string;
  end_date: string | null; position: string | null; status: string; has_file: boolean;
};
type LeaveBalance = { year: number; entitled_days: number; used_days: number; remaining_days: number };
type LeaveRequestRecord = { id: string; start_date: string; end_date: string; start_session: string; end_session: string; days: number; reason: string | null; status: string; created_by: string; notification_status: string; notified_at: string | null };
type Compensation = {
  id: string; base_salary: string; allowances: Record<string, string>; currency: string; effective_from: string;
};
type Department = { id: string; name: string; parent_id: string | null };
type Role = { id: string; code: string; name: string; description: string | null };
type Permission = { id: string; code: string; description: string; scope_type: string; risk_level: string };
type RoleGrant = { permission_code: string; scope: string };
type UserRecord = {
  id: string;
  dashboard_username: string | null;
  employee_id: string | null;
  discord_user_id: string | null;
  role_id: string | null;
  role_code: string | null;
  is_active: boolean;
};
type EffectivePermission = { permission_code: string; allowed: boolean; reason: string; effective_scope: string | null };
type TelegramLinkCode = { code: string; expires_at: string };
type VerificationRecord = { id: string; reason_code: string; subject: string; from_address: string; received_at: string; created_at: string };
type VerificationDetail = { id: string; status: string; reason_code: string; subject: string; from_address: string; received_at: string; body_text: string };
type VerificationLeaveDraft = { employee_code: string; start_date: string; end_date: string; start_session?: string; end_session?: string; previous_start_date: string; previous_end_date: string; previous_start_session?: string; previous_end_session?: string };
type DocumentRecord = { id: string; title: string; document_no: string | null; version: string | null; status: string; source_name: string; effective_from: string | null; effective_to: string | null; created_at: string };
type DocumentConflictRecord = { id: string; status: string; created_at: string; differences: Record<string, unknown>; document_a: { id: string; title: string; document_no: string | null; version: string | null; status: string }; document_b: { id: string; title: string; document_no: string | null; version: string | null; status: string } };
type ConflictPoint = { topic: string; claim_a: string; claim_b: string; relation: string; severity: string; evidence_a: string; evidence_b: string; citation_a: string; citation_b: string };
type DocumentConflictDetail = { id: string; status: string; differences: Record<string, unknown>; document_a: { id: string; title: string; document_no: string | null; version: string | null; effective_from: string | null; content: string }; document_b: { id: string; title: string; document_no: string | null; version: string | null; effective_from: string | null; content: string } };

type ImportPreview = { row: string; message: string };
type ImportMappingRecord = { id: string; name: string; mapping: Record<string, string> };

function encodeBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 32_768) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 32_768));
  }
  return btoa(binary);
}
type ComponentState = { component: string; status: string; last_seen_at: string | null; details: Record<string, unknown> };
type IncidentRecord = { id: string; component: string; severity: string; title: string; details: string | null; status: string; occurrence_count: number; last_seen_at: string };
type BackupRecord = { id: string; status: string; size_bytes: number | null; error_code: string | null; started_at: string; finished_at: string | null };
type MCPServerRecord = { id: string; name: string; transport: string; data_policy: string; enabled: boolean; status: string };
type MCPToolRecord = { id: string; local_name: string; remote_name: string; description: string; enabled: boolean; approved: boolean; required_permission: string; risk_level: string; sensitivity: string; requires_confirmation: boolean; read_only: boolean };
type ContractTemplateRecord = { id: string; name: string; contract_type: string; version: number; placeholders: string[]; is_active: boolean };
type ContractRecord = { id: string; employee_id: string; employee_name: string; contract_no: string; contract_type: string; start_date: string; end_date: string | null; status: string; has_file: boolean };
type ContractDraftInfo = { draft_id: string; confirmation_hash: string; employee: string; contract_no: string; contract_type: string; start_date: string; end_date: string | null; expires_at: string; confirmation_required: boolean };
type VehicleRecord = { id: string; employee_id: string | null; employee_code: string | null; employee_name: string | null; owner_name_masked: string | null; license_plate: string; license_plate_masked: string; color: string | null; brand_model: string | null; vehicle_type: string; monthly_parking_enrolled: boolean; is_active: boolean; notes: string | null };
type AssetRecord = { id: string; asset_code: string; company_id: string | null; name: string; category: string; serial_number: string | null; status: string; assigned_employee_id: string | null; assigned_employee_code: string | null; assigned_employee_name: string | null; assigned_at: string | null; purchase_date: string | null; notes: string | null };

const emptyEmployee = {
  employee_code: "", full_name: "", dob: "", gender: "", work_email: "",
  personal_email: "", phone: "", position: "", department_id: "", manager_id: "",
  hire_date: "", termination_date: "", status: "active", national_id: "", address: "", notes: "",
};

export default function App() {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [csrf, setCsrf] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [tab, setTab] = useState("employees");
  const [busy, setBusy] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [employees, setEmployees] = useState<Employee[]>([]);
  const [employeeTotal, setEmployeeTotal] = useState(0);
  const [employeePage, setEmployeePage] = useState(1);
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [departments, setDepartments] = useState<Department[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [permissions, setPermissions] = useState<Permission[]>([]);
  const [users, setUsers] = useState<UserRecord[]>([]);
  const [selectedRole, setSelectedRole] = useState("");
  const [grants, setGrants] = useState<RoleGrant[]>([]);
  const [search, setSearch] = useState("");
  const [showEmployeeForm, setShowEmployeeForm] = useState(false);
  const [employeeForm, setEmployeeForm] = useState(emptyEmployee);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [newDepartment, setNewDepartment] = useState("");
  const [newUsername, setNewUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRoleId, setNewRoleId] = useState("");
  const [newEmployeeId, setNewEmployeeId] = useState("");
  const [newDiscordId, setNewDiscordId] = useState("");
  const [discordDrafts, setDiscordDrafts] = useState<Record<string, string>>({});
  const [overrideUserId, setOverrideUserId] = useState("");
  const [overridePermission, setOverridePermission] = useState("");
  const [overrideEffect, setOverrideEffect] = useState("grant");
  const [overrideScope, setOverrideScope] = useState("all");
  const [overrideExpiry, setOverrideExpiry] = useState("");
  const [effectivePermissions, setEffectivePermissions] = useState<EffectivePermission[]>([]);
  const [detailEmployee, setDetailEmployee] = useState<EmployeeDetail | null>(null);
  const [detailTab, setDetailTab] = useState("info");
  const [employeeHistory, setEmployeeHistory] = useState<EmployeeHistory[]>([]);
  const [employeeContracts, setEmployeeContracts] = useState<EmployeeContract[]>([]);
  const [leaveBalances, setLeaveBalances] = useState<LeaveBalance[]>([]);
  const [employeeLeaveRequests, setEmployeeLeaveRequests] = useState<LeaveRequestRecord[]>([]);
  const [compensations, setCompensations] = useState<Compensation[]>([]);
  const [telegramLinked, setTelegramLinked] = useState<boolean | null>(null);
  const [telegramLinkCode, setTelegramLinkCode] = useState<TelegramLinkCode | null>(null);
  const [discordLinked, setDiscordLinked] = useState<boolean | null>(null);
  const [discordLinkCode, setDiscordLinkCode] = useState<TelegramLinkCode | null>(null);
  const [scopeUserId, setScopeUserId] = useState("");
  const [scopeDepartmentIds, setScopeDepartmentIds] = useState<string[]>([]);
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [documentPreview, setDocumentPreview] = useState<{ title: string; content: string } | null>(null);
  const [documentConflicts, setDocumentConflicts] = useState<DocumentConflictRecord[]>([]);
  const [documentConflictDetail, setDocumentConflictDetail] = useState<DocumentConflictDetail | null>(null);
  const [verificationItems, setVerificationItems] = useState<VerificationRecord[]>([]);
  const [verificationDetail, setVerificationDetail] = useState<VerificationDetail | null>(null);
  const [verificationLeave, setVerificationLeave] = useState<VerificationLeaveDraft>({ employee_code: "", start_date: "", end_date: "", start_session: "full", end_session: "full", previous_start_date: "", previous_end_date: "", previous_start_session: "full", previous_end_session: "full" });
  const [docxTemplatePath, setDocxTemplatePath] = useState("");
  const [docxOutputName, setDocxOutputName] = useState("");
  const [docxReplacements, setDocxReplacements] = useState("{\n  \"full_name\": \"\"\n}");
  const [createdDocxPath, setCreatedDocxPath] = useState("");
  const [pdfTransformJson, setPdfTransformJson] = useState('{\n  "operation": "merge",\n  "input_paths": ["D:/HR_AI/workspace/a.pdf", "D:/HR_AI/workspace/b.pdf"],\n  "output_name": "merged.pdf",\n  "pages": [],\n  "rotation": null\n}');
  const [pdfTransformPath, setPdfTransformPath] = useState("");
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importContentB64, setImportContentB64] = useState("");
  const [sheetSource, setSheetSource] = useState({ spreadsheet_id: "", range: "" });
  const [importMappingName, setImportMappingName] = useState("");
  const [importMappingText, setImportMappingText] = useState("{}");
  const [savedImportMappings, setSavedImportMappings] = useState<ImportMappingRecord[]>([]);
  const [importPreview, setImportPreview] = useState<{ batch_id: string; valid_rows: number; total_rows: number; errors: ImportPreview[]; preview: { employee_code: string; full_name: string }[]; confirmation_hash: string | null; duplicate?: boolean } | null>(null);
  const [components, setComponents] = useState<ComponentState[]>([]);
  const [incidents, setIncidents] = useState<IncidentRecord[]>([]);
  const [backups, setBackups] = useState<BackupRecord[]>([]);
  const [sandboxRoot, setSandboxRoot] = useState("D:/HR_Agent_Box");
  const [sandboxRootInput, setSandboxRootInput] = useState("D:/HR_Agent_Box");
  const [sandboxRootSource, setSandboxRootSource] = useState<"default" | "database">("default");
  const [savingSandboxRoot, setSavingSandboxRoot] = useState(false);
  const [vehicles, setVehicles] = useState<VehicleRecord[]>([]);
  const [vehicleQuery, setVehicleQuery] = useState("");
  const [parkingMonth, setParkingMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [vehicleForm, setVehicleForm] = useState({ employee_id: "", owner_name: "", license_plate: "", color: "", brand_model: "", vehicle_type: "motorbike", notes: "" });
  const [assets, setAssets] = useState<AssetRecord[]>([]);
  const [assetForm, setAssetForm] = useState({ asset_code: "", name: "", category: "laptop", serial_number: "", notes: "" });
  const [assetAssignEmployeeId, setAssetAssignEmployeeId] = useState<Record<string, string>>({});
  const [mcpServers, setMcpServers] = useState<MCPServerRecord[]>([]);
  const [mcpTools, setMcpTools] = useState<MCPToolRecord[]>([]);
  const [mcpForm, setMcpForm] = useState({ name: "", transport: "streamable_http", data_policy: "local_only", config: '{\n  "url": "http://127.0.0.1:9100/mcp"\n}' });
  const [contractTemplates, setContractTemplates] = useState<ContractTemplateRecord[]>([]);
  const [contractRows, setContractRows] = useState<ContractRecord[]>([]);
  const [contractForm, setContractForm] = useState({ employee_id: "", template_id: "", start_date: "", end_date: "" });
  const [templateForm, setTemplateForm] = useState({ name: "", contract_type: "probation", version: 1, file_name: "", placeholders: "full_name,employee_code,position,department,start_date,end_date,contract_no" });
  const [contractDraft, setContractDraft] = useState<ContractDraftInfo | null>(null);
  const [printers, setPrinters] = useState<string[]>([]);
  const [selectedPrinter, setSelectedPrinter] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const headers = new Headers(init.headers);
    if (init.body) headers.set("Content-Type", "application/json");
    if (["POST", "PUT", "PATCH", "DELETE"].includes((init.method ?? "GET").toUpperCase()) && csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
    const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: "same-origin" });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail ?? `Yêu cầu lỗi (${response.status})`);
    }
    if (response.status === 204) return undefined as T;
    return response.json() as Promise<T>;
  }, [csrf]);

  const loadEmployees = useCallback(async (page = employeePage) => {
    const params = new URLSearchParams({ page: String(page), page_size: "20" });
    if (search.trim()) params.set("q", search.trim());
    if (departmentFilter) params.set("department_id", departmentFilter);
    if (statusFilter) params.set("status", statusFilter);
    const result = await api<{ items: Employee[]; total: number }>(`/employees?${params}`);
    setEmployees(result.items);
    setEmployeeTotal(result.total);
  }, [api, departmentFilter, employeePage, search, statusFilter]);

  const loadDashboard = useCallback(async () => {
    const departmentData = await api<Department[]>('/departments');
    setDepartments(departmentData);
    if (user?.role === "superadmin") {
      const roleData = await api<Role[]>('/roles');
      setRoles(roleData);
      const [permissionData, userData] = await Promise.all([
        api<Permission[]>('/permissions'),
        api<UserRecord[]>('/users'),
      ]);
      setPermissions(permissionData);
      setUsers(userData);
      setDiscordDrafts(
        Object.fromEntries(userData.map((item) => [item.id, item.discord_user_id ?? ""]))
      );
      setNewRoleId((old) => old || roleData.find((role) => role.code === "employee")?.id || "");
      setSelectedRole((old) => old || roleData[0]?.id || "");
    }
  }, [api, user?.role]);

  useEffect(() => {
    api<CurrentUser>('/auth/me')
      .then((current) => {
        setUser(current);
        setCsrf(current.csrf_token);
      })
      .catch(() => undefined);
  }, [api]);

  useEffect(() => {
    if (!user) return;
    loadDashboard().catch((cause: unknown) => setError(message(cause)));
  }, [user, loadDashboard]);

  useEffect(() => {
    if (!user) return;
    loadEmployees().catch((cause: unknown) => setError(message(cause)));
  }, [user, loadEmployees]);

  useEffect(() => {
    if (!user || tab !== "documents") return;
    Promise.all([
      api<DocumentRecord[]>("/documents?status=pending"),
      api<DocumentConflictRecord[]>("/documents/conflicts/list?status=open"),
    ])
      .then(([pendingDocuments, conflicts]) => { setDocuments(pendingDocuments); setDocumentConflicts(conflicts); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "verification") return;
    api<VerificationRecord[]>("/verification-items")
      .then(setVerificationItems)
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "imports") return;
    api<ImportMappingRecord[]>("/imports/mappings").then(setSavedImportMappings)
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "operations") return;
    Promise.all([
      api<ComponentState[]>("/system/components"),
      api<IncidentRecord[]>("/incidents"),
      api<BackupRecord[]>("/backups"),
      api<Record<string, { path?: string; source?: "default" | "database" }>>("/settings"),
    ]).then(([componentRows, incidentRows, backupRows, settingsMap]) => {
      setComponents(componentRows); setIncidents(incidentRows); setBackups(backupRows);
      const configured = settingsMap.desktop_agent_root;
      if (configured?.path) {
        setSandboxRoot(configured.path);
        setSandboxRootInput(configured.path);
        setSandboxRootSource(configured.source === "database" ? "database" : "default");
      }
    }).catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "desktop") return;
    api<Record<string, { path?: string; source?: "default" | "database" }>>("/settings")
      .then((settingsMap) => {
        const configured = settingsMap.desktop_agent_root;
        if (configured?.path) {
          setSandboxRoot(configured.path);
          setSandboxRootInput(configured.path);
          setSandboxRootSource(configured.source === "database" ? "database" : "default");
        }
      })
      .catch(() => undefined);
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "vehicles") return;
    const params = vehicleQuery.trim() ? `?q=${encodeURIComponent(vehicleQuery.trim())}` : "";
    api<VehicleRecord[]>(`/vehicles${params}`)
      .then(setVehicles)
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user, vehicleQuery]);

  useEffect(() => {
    if (!user || tab !== "assets") return;
    api<AssetRecord[]>("/assets")
      .then(setAssets)
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "mcp") return;
    Promise.all([api<MCPServerRecord[]>("/mcp/servers"), api<MCPToolRecord[]>("/mcp/tools")])
      .then(([servers, tools]) => { setMcpServers(servers); setMcpTools(tools); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "contracts") return;
    Promise.all([api<ContractTemplateRecord[]>("/contract-templates"), api<ContractRecord[]>("/contracts")])
      .then(([templates, records]) => { setContractTemplates(templates); setContractRows(records); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  async function resolveVerification(itemId: string, status: "resolved" | "rejected", createLeaveRequest = false, cancelLeaveRequest = false, replaceLeaveRequest = false, note = "") {
    try {
      await api(`/verification-items/${itemId}`, {
        method: "PATCH",
        body: JSON.stringify({ status, create_leave_request: createLeaveRequest,
          cancel_leave_request: cancelLeaveRequest,
          replace_leave_request: replaceLeaveRequest,
          note,
          ...(createLeaveRequest || cancelLeaveRequest || replaceLeaveRequest ? verificationLeave : {}) }),
      });
      setVerificationItems((items) => items.filter((item) => item.id !== itemId));
      setVerificationDetail(null);
      setVerificationLeave({ employee_code: "", start_date: "", end_date: "", start_session: "full", end_session: "full", previous_start_date: "", previous_end_date: "", previous_start_session: "full", previous_end_session: "full" });
      setNotice(createLeaveRequest ? "Đã xác minh email và tạo đơn nghỉ đã duyệt, đồng thời cập nhật số dư phép." : cancelLeaveRequest ? "Đã hủy đơn nghỉ khớp email và hoàn số dư phép." : replaceLeaveRequest ? "Đã thay thế đơn nghỉ cũ và cập nhật số dư phép." : status === "resolved" ? "Đã đánh dấu email đã được HR xác minh." : "Đã đánh dấu email không hợp lệ.");
    } catch (cause) {
      setError(message(cause));
    }
  }

  async function reviewDocument(documentId: string, status: "active" | "disputed") {
    try {
      await api(`/documents/${documentId}/review`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      setDocuments((current) => current.filter((document) => document.id !== documentId));
      setNotice(status === "active" ? "Đã duyệt tài liệu." : "Đã đánh dấu tài liệu cần xem.");
    } catch (cause) {
      setError(message(cause));
    }
  }

  async function decideDocumentConflict(conflictId: string, choice: "apply_a" | "apply_b" | "reject_b") {
    try {
      await api(`/documents/conflicts/${conflictId}/decision`, {
        method: "POST", body: JSON.stringify({ choice }),
      });
      setDocumentConflicts((items) => items.filter((item) => item.id !== conflictId));
      setDocumentConflictDetail(null);
      setNotice(choice === "reject_b" ? "Đã từ chối tài liệu mới; tài liệu cũ tiếp tục hiệu lực." : "Đã ghi nhận tài liệu được chọn và lưu quyết định.");
    } catch (cause) { setError(message(cause)); }
  }

  async function fillDocxTemplate(event: FormEvent) {
    event.preventDefault();
    setError("");
    setCreatedDocxPath("");
    let replacements: Record<string, string>;
    try {
      const value: unknown = JSON.parse(docxReplacements);
      if (!value || typeof value !== "object" || Array.isArray(value)
          || !Object.values(value).every((item) => typeof item === "string")) {
        throw new Error("Nhập một JSON object gồm placeholder và chuỗi thay thế.");
      }
      replacements = value as Record<string, string>;
    } catch (cause) {
      setError(message(cause));
      return;
    }
    if (!window.confirm(`Tạo bản DOCX mới “${docxOutputName}” từ mẫu đã chọn? Tệp được lưu trong thư mục HR_AI/contracts và không ghi đè tệp cũ.`)) return;
    try {
      const result = await api<{ path: string }>("/desktop/office/docx/fill", {
        method: "POST",
        body: JSON.stringify({ template_path: docxTemplatePath, output_name: docxOutputName,
          replacements, confirmed: true }),
      });
      setCreatedDocxPath(result.path);
      setNotice("Đã tạo bản DOCX mới từ mẫu.");
    } catch (cause) { setError(message(cause)); }
  }

  async function transformPdf(event: FormEvent) {
    event.preventDefault();
    setError(""); setPdfTransformPath("");
    let operation: { operation: string; input_paths: string[]; output_name: string; pages?: number[]; rotation?: number | null };
    try {
      const value: unknown = JSON.parse(pdfTransformJson);
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Nhập JSON object mô tả thao tác PDF.");
      operation = value as typeof operation;
      if (!Array.isArray(operation.input_paths) || !operation.output_name || !["merge", "rotate", "extract_pages"].includes(operation.operation)) {
        throw new Error("Cần operation hợp lệ, input_paths và output_name.");
      }
    } catch (cause) { setError(message(cause)); return; }
    try {
      const prepared = await api<{ confirmation_id: string; confirmation_hash: string; operation: string; input_count: number; output_name: string }>("/desktop/office/pdf/prepare", {
        method: "POST", body: JSON.stringify(operation),
      });
      const confirmed = window.confirm(`Thực hiện ${prepared.operation} với ${prepared.input_count} PDF, tạo “${prepared.output_name}” trong workspace? Payload đã lưu và sẽ hết hạn sau 10 phút.`);
      if (!confirmed) { setNotice("Thao tác PDF đã chuẩn bị; chưa thực hiện. Xác nhận sẽ hết hạn sau 10 phút."); return; }
      const result = await api<{ path: string }>("/desktop/office/pdf/confirm", {
        method: "POST", body: JSON.stringify({ confirmation_id: prepared.confirmation_id, confirmation_hash: prepared.confirmation_hash }),
      });
      setPdfTransformPath(result.path);
      setNotice("Đã xử lý PDF.");
    } catch (cause) { setError(message(cause)); }
  }

  useEffect(() => {
    if (!selectedRole) return;
    api<RoleGrant[]>(`/roles/${selectedRole}/permissions`)
      .then(setGrants)
      .catch((cause: unknown) => setError(message(cause)));
  }, [selectedRole, api]);

  async function login(event: FormEvent) {
    event.preventDefault();
    setError(""); setBusy(true);
    try {
      const result = await api<{ user_id: string; username: string; csrf_token: string }>("/auth/login", {
        method: "POST", body: JSON.stringify({ username, password }),
      });
      setCsrf(result.csrf_token);
      setUser({ id: result.user_id, username: result.username, role: null, csrf_token: result.csrf_token });
      setPassword("");
    } catch (cause) { setError(message(cause)); }
    finally { setBusy(false); }
  }

  async function logout() {
    try { await api('/auth/logout', { method: "POST" }); } catch { /* expired session is already logged out */ }
    setUser(null); setCsrf(""); setEmployees([]); setEmployeeTotal(0); setDepartments([]);
    setRoles([]); setPermissions([]); setUsers([]); setGrants([]); setEffectivePermissions([]);
    setDetailEmployee(null); setEmployeeHistory([]); setEmployeeContracts([]); setLeaveBalances([]); setEmployeeLeaveRequests([]);
    setCompensations([]); setTelegramLinked(null); setScopeUserId(""); setScopeDepartmentIds([]);
  }

  async function saveEmployee(event: FormEvent) {
    event.preventDefault(); setError(""); setBusy(true);
    const body = {
      ...employeeForm,
      work_email: employeeForm.work_email || null,
      personal_email: employeeForm.personal_email || null,
      gender: employeeForm.gender || null,
      phone: employeeForm.phone || null,
      position: employeeForm.position || null,
      department_id: employeeForm.department_id || null,
      manager_id: employeeForm.manager_id || null,
      dob: employeeForm.dob || null,
      hire_date: employeeForm.hire_date || null,
      termination_date: employeeForm.termination_date || null,
      national_id: employeeForm.national_id || null,
      address: employeeForm.address || null,
      notes: employeeForm.notes || null,
    };
    try {
      await api(`/employees${editingId ? `/${editingId}` : ""}`, {
        method: editingId ? "PATCH" : "POST", body: JSON.stringify(body),
      });
      setNotice(editingId ? "Đã cập nhật hồ sơ." : "Đã tạo hồ sơ nhân viên.");
      setShowEmployeeForm(false); setEditingId(null); setEmployeeForm(emptyEmployee);
      if (!editingId) setEmployeePage(1);
      await loadEmployees(editingId ? employeePage : 1);
    } catch (cause) { setError(message(cause)); }
    finally { setBusy(false); }
  }

  async function editEmployee(employee: Employee) {
    try {
      const detail = await api<EmployeeDetail>(`/employees/${employee.id}`);
      setEditingId(employee.id);
      setEmployeeForm({
        employee_code: detail.employee_code, full_name: detail.full_name,
        dob: detail.dob ?? "", gender: detail.gender ?? "", work_email: detail.work_email ?? "",
        personal_email: detail.personal_email ?? "", phone: detail.phone ?? "",
        position: detail.position ?? "", department_id: detail.department_id ?? "",
        manager_id: detail.manager_id ?? "", hire_date: detail.hire_date ?? "",
        termination_date: detail.termination_date ?? "", status: detail.status,
        national_id: detail.national_id ?? "", address: detail.address ?? "", notes: detail.notes ?? "",
      });
      setShowEmployeeForm(true);
    } catch (cause) { setError(message(cause)); }
  }

  async function terminateEmployee(employee: Employee) {
    if (!window.confirm(`Chuyển ${employee.full_name} sang trạng thái đã nghỉ việc?`)) return;
    try {
      await api(`/employees/${employee.id}`, {
        method: "PATCH", body: JSON.stringify({ status: "terminated", termination_date: new Date().toISOString().slice(0, 10) }),
      });
      setNotice("Đã cập nhật trạng thái nhân viên."); await loadEmployees();
    } catch (cause) { setError(message(cause)); }
  }

  async function addDepartment(event: FormEvent) {
    event.preventDefault();
    try {
      await api('/departments', { method: "POST", body: JSON.stringify({ name: newDepartment }) });
      setNewDepartment(""); setNotice("Đã thêm phòng ban."); await loadDashboard();
    } catch (cause) { setError(message(cause)); }
  }

  async function addUser(event: FormEvent) {
    event.preventDefault();
    try {
      await api('/users', { method: "POST", body: JSON.stringify({
        dashboard_username: newUsername, password: newPassword, role_id: newRoleId,
        employee_id: newEmployeeId || null,
        discord_user_id: newDiscordId.trim() || null,
      }) });
      setNewUsername(""); setNewPassword(""); setNewEmployeeId(""); setNewDiscordId("");
      setNotice("Đã tạo tài khoản."); await loadDashboard();
    } catch (cause) { setError(message(cause)); }
  }

  async function saveUserDiscord(target: UserRecord) {
    const raw = (discordDrafts[target.id] ?? target.discord_user_id ?? "").trim();
    if (raw && !/^\d+$/.test(raw)) {
      setError("Discord User ID chỉ được chứa chữ số (Snowflake 64-bit).");
      return;
    }
    try {
      const updated = await api<UserRecord>(`/users/${target.id}/discord`, {
        method: "PUT",
        body: JSON.stringify({ discord_user_id: raw || null }),
      });
      setUsers((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      setDiscordDrafts((current) => ({ ...current, [updated.id]: updated.discord_user_id ?? "" }));
      setNotice(
        updated.discord_user_id
          ? `Đã gán Discord ID ${updated.discord_user_id} cho ${updated.dashboard_username ?? "tài khoản"}.`
          : `Đã gỡ Discord ID của ${updated.dashboard_username ?? "tài khoản"}.`
      );
    } catch (cause) { setError(message(cause)); }
  }

  async function changeUserRole(target: UserRecord, roleId: string) {
    try {
      await api(`/users/${target.id}/role`, { method: "PUT", body: JSON.stringify({ role_id: roleId }) });
      setNotice("Đã cập nhật vai trò."); await loadDashboard();
    } catch (cause) { setError(message(cause)); }
  }

  async function changeUserActive(target: UserRecord) {
    try {
      await api(`/users/${target.id}/active`, { method: "PUT", body: JSON.stringify({ is_active: !target.is_active }) });
      setNotice("Đã cập nhật trạng thái tài khoản."); await loadDashboard();
    } catch (cause) { setError(message(cause)); }
  }

  function toggleGrant(permission: Permission, checked: boolean) {
    setGrants((current) => {
      const rest = current.filter((item) => item.permission_code !== permission.code);
      if (!checked) return rest;
      return [...rest, { permission_code: permission.code, scope: defaultScope(permission.scope_type) }];
    });
  }

  function setGrantScope(code: string, scope: string) {
    setGrants((current) => current.map((item) => item.permission_code === code ? { ...item, scope } : item));
  }

  async function saveRolePermissions() {
    try {
      await api(`/roles/${selectedRole}/permissions`, { method: "PUT", body: JSON.stringify({ permissions: grants }) });
      setNotice("Đã lưu ma trận quyền.");
    } catch (cause) { setError(message(cause)); }
  }

  async function restoreRoleDefaults() {
    try {
      setGrants(await api<RoleGrant[]>(`/roles/${selectedRole}/permissions/restore-defaults`, { method: "POST" }));
      setNotice("Đã khôi phục quyền mặc định của vai trò.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveOverride(event: FormEvent) {
    event.preventDefault();
    if (!overrideUserId || !overridePermission) return;
    try {
      await api(`/users/${overrideUserId}/overrides`, {
        method: "PUT",
        body: JSON.stringify({
          permission_code: overridePermission,
          effect: overrideEffect,
          scope: overrideScope,
          expires_at: overrideExpiry ? new Date(overrideExpiry).toISOString() : null,
        }),
      });
      setNotice("Đã lưu override quyền.");
    } catch (cause) { setError(message(cause)); }
  }

  async function loadEffectivePermissions() {
    if (!overrideUserId) return;
    try {
      setEffectivePermissions(await api<EffectivePermission[]>(`/users/${overrideUserId}/effective-permissions`));
    } catch (cause) { setError(message(cause)); }
  }

  async function openEmployeeDetails(employee: Employee) {
    setError("");
    try {
      const detail = await api<EmployeeDetail>(`/employees/${employee.id}`);
      setDetailEmployee(detail);
      setDetailTab("info");
      setEmployeeHistory([]); setEmployeeContracts([]); setLeaveBalances([]); setEmployeeLeaveRequests([]);
      setCompensations([]); setTelegramLinked(null); setTelegramLinkCode(null);
      setDiscordLinked(null); setDiscordLinkCode(null);
    } catch (cause) { setError(message(cause)); }
  }

  async function selectEmployeeDetailTab(tabName: string) {
    setDetailTab(tabName);
    setTelegramLinkCode(null);
    setDiscordLinkCode(null);
    if (!detailEmployee) return;
    try {
      if (tabName === "history") {
        setEmployeeHistory(await api<EmployeeHistory[]>(`/employees/${detailEmployee.id}/history`));
      } else if (tabName === "contracts") {
        setEmployeeContracts(await api<EmployeeContract[]>(`/employees/${detailEmployee.id}/contracts`));
      } else if (tabName === "leave") {
        const [balances, requests] = await Promise.all([
          api<LeaveBalance[]>(`/employees/${detailEmployee.id}/leave-balances`),
          api<LeaveRequestRecord[]>(`/employees/${detailEmployee.id}/leave-requests`),
        ]);
        setLeaveBalances(balances);
        setEmployeeLeaveRequests(requests);
      } else if (tabName === "salary") {
        setCompensations(await api<Compensation[]>(`/employees/${detailEmployee.id}/compensation`));
      } else if (tabName === "telegram") {
        const [telegramResult, discordResult] = await Promise.all([
          api<{ linked: boolean }>(`/employees/${detailEmployee.id}/telegram-status`),
          api<{ linked: boolean }>(`/employees/${detailEmployee.id}/discord-status`),
        ]);
        setTelegramLinked(telegramResult.linked);
        setDiscordLinked(discordResult.linked);
      }
    } catch (cause) { setError(message(cause)); }
  }

  async function createTelegramLinkCode() {
    if (!detailEmployee) return;
    setError(""); setNotice("");
    try {
      const result = await api<TelegramLinkCode>(`/employees/${detailEmployee.id}/telegram-link-code`, {
        method: "POST",
      });
      setTelegramLinkCode(result);
      setNotice("Mã chỉ hiển thị trong phiên này. Gửi mã cho nhân viên để họ nhập trong chat riêng với bot.");
    } catch (cause) { setError(message(cause)); }
  }

  async function unlinkTelegram() {
    if (!detailEmployee || !window.confirm(`Gỡ liên kết Telegram của ${detailEmployee.full_name}?`)) return;
    setError(""); setNotice("");
    try {
      await api(`/employees/${detailEmployee.id}/telegram-link`, { method: "DELETE" });
      setTelegramLinked(false);
      setTelegramLinkCode(null);
      setNotice("Đã gỡ liên kết Telegram.");
    } catch (cause) { setError(message(cause)); }
  }

  async function createDiscordLinkCode() {
    if (!detailEmployee) return;
    setError(""); setNotice("");
    try {
      const result = await api<TelegramLinkCode>(`/employees/${detailEmployee.id}/discord-link-code`, {
        method: "POST",
      });
      setDiscordLinkCode(result);
      setNotice("Mã Discord chỉ hiển thị trong phiên này và hết hạn sau 10 phút.");
    } catch (cause) { setError(message(cause)); }
  }

  async function unlinkDiscord() {
    if (!detailEmployee || !window.confirm(`Gỡ liên kết Discord của ${detailEmployee.full_name}?`)) return;
    setError(""); setNotice("");
    try {
      await api(`/employees/${detailEmployee.id}/discord-link`, { method: "DELETE" });
      setDiscordLinked(false);
      setDiscordLinkCode(null);
      setNotice("Đã gỡ liên kết Discord.");
    } catch (cause) { setError(message(cause)); }
  }

  async function selectScopeUser(userId: string) {
    setScopeUserId(userId);
    setScopeDepartmentIds([]);
    if (!userId) return;
    try {
      setScopeDepartmentIds(await api<string[]>(`/users/${userId}/scope-departments`));
    } catch (cause) { setError(message(cause)); }
  }

  async function saveScopeDepartments() {
    if (!scopeUserId) return;
    try {
      await api(`/users/${scopeUserId}/scope-departments`, {
        method: "PUT", body: JSON.stringify({ department_ids: scopeDepartmentIds }),
      });
      setNotice("Đã cập nhật phạm vi phòng ban.");
    } catch (cause) { setError(message(cause)); }
  }

  async function inspectImport(event: FormEvent) {
    event.preventDefault();
    if (!importFile) return;
    try {
      const form = new FormData();
      form.set("file", importFile);
      form.set("mapping_json", importMappingText);
      const response = await fetch("/api/v1/imports/inspect", {
        method: "POST", body: form, credentials: "same-origin",
        headers: csrf ? { "X-CSRF-Token": csrf } : {},
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? `Yêu cầu lỗi (${response.status})`);
      setImportContentB64(encodeBase64(await importFile.arrayBuffer()));
      setImportPreview(data);
      setNotice(data.duplicate ? "Tệp này đã được import trước đó; hệ thống không tạo hồ sơ trùng." : "Đã kiểm tra tệp. Hãy rà bản xem trước và xác nhận.");
    } catch (cause) { setError(message(cause)); }
  }

  async function inspectGoogleSheet(event: FormEvent) {
    event.preventDefault();
    try {
      const mapping = JSON.parse(importMappingText) as Record<string, string>;
      const data = await api<{ content_b64?: string; batch_id: string; duplicate?: boolean; valid_rows: number; total_rows: number; errors: ImportPreview[]; preview: { employee_code: string; full_name: string }[]; confirmation_hash: string | null }>("/imports/google-sheets/inspect", {
        method: "POST", body: JSON.stringify({ ...sheetSource, column_mapping: mapping }),
      });
      setImportContentB64(data.content_b64 ?? "");
      setImportPreview(data);
      setNotice(data.duplicate ? "Phạm vi Google Sheet này đã được import trước đó." : "Đã đọc Google Sheet. Hãy rà bản xem trước và xác nhận.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveImportMapping() {
    try {
      const mapping = JSON.parse(importMappingText) as Record<string, string>;
      const saved = await api<ImportMappingRecord>("/imports/mappings", {
        method: "PUT", body: JSON.stringify({ name: importMappingName, mapping }),
      });
      setSavedImportMappings((items) => [...items.filter((item) => item.id !== saved.id), saved]
        .sort((a, b) => a.name.localeCompare(b.name)));
      setNotice("Đã lưu mapping cột.");
    } catch (cause) { setError(message(cause)); }
  }

  async function commitImport() {
    if (!importContentB64 || !importPreview?.confirmation_hash) return;
    if (!window.confirm(`Xác nhận import ${importPreview.valid_rows} hồ sơ mới? Hồ sơ trùng sẽ bị từ chối, không ghi đè.`)) return;
    try {
      await api(`/imports/${importPreview.batch_id}/commit`, {
        method: "POST",
        body: JSON.stringify({ confirmation_hash: importPreview.confirmation_hash, content_b64: importContentB64 }),
      });
      setImportPreview(null);
      setImportFile(null);
      setImportContentB64("");
      setNotice("Đã import hồ sơ nhân viên.");
      await loadEmployees(1);
    } catch (cause) { setError(message(cause)); }
  }

  async function requestBackup() {
    try {
      await api("/backups/run", { method: "POST" });
      setNotice("Đã thêm yêu cầu sao lưu vào worker.");
      setBackups(await api<BackupRecord[]>("/backups"));
    } catch (cause) { setError(message(cause)); }
  }

  async function saveSandboxRoot(event: FormEvent) {
    event.preventDefault();
    setSavingSandboxRoot(true);
    setError("");
    try {
      const result = await api<{
        key: string;
        value: { path: string };
        applied_to_desktop_agent?: boolean;
      }>("/settings/desktop_agent_root", {
        method: "PUT",
        body: JSON.stringify({ value: { path: sandboxRootInput.trim() } }),
      });
      setSandboxRoot(result.value.path);
      setSandboxRootInput(result.value.path);
      setSandboxRootSource("database");
      setNotice(
        result.applied_to_desktop_agent
          ? `Đã cập nhật thư mục sandbox thành ${result.value.path} và áp dụng ngay cho Desktop Agent.`
          : `Đã lưu thư mục sandbox ${result.value.path} vào hệ thống. Desktop Agent sẽ tự đồng bộ khi chạy lại.`,
      );
    } catch (cause) {
      setError(message(cause));
    } finally {
      setSavingSandboxRoot(false);
    }
  }

  async function setIncidentStatus(id: string, status: "acknowledged" | "resolved") {
    try {
      await api(`/incidents/${id}`, { method: "PATCH", body: JSON.stringify({ status }) });
      setIncidents(await api<IncidentRecord[]>("/incidents"));
    } catch (cause) { setError(message(cause)); }
  }

  async function addVehicle(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      await api<VehicleRecord>("/vehicles", {
        method: "POST",
        body: JSON.stringify({
          employee_id: vehicleForm.employee_id || null,
          owner_name: vehicleForm.owner_name.trim() || null,
          license_plate: vehicleForm.license_plate.trim(),
          color: vehicleForm.color.trim() || null,
          brand_model: vehicleForm.brand_model.trim() || null,
          vehicle_type: vehicleForm.vehicle_type,
          notes: vehicleForm.notes.trim() || null,
        }),
      });
      setVehicleForm({ employee_id: "", owner_name: "", license_plate: "", color: "", brand_model: "", vehicle_type: "motorbike", notes: "" });
      setVehicles(await api<VehicleRecord[]>("/vehicles"));
      setNotice("Đã thêm xe (biển số và tên chủ xe đã mã hóa + che PII trong PostgreSQL).");
    } catch (cause) { setError(message(cause)); }
  }

  async function addAsset(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      await api<AssetRecord>("/assets", {
        method: "POST",
        body: JSON.stringify({
          asset_code: assetForm.asset_code.trim(),
          name: assetForm.name.trim(),
          category: assetForm.category,
          serial_number: assetForm.serial_number.trim() || null,
          notes: assetForm.notes.trim() || null,
        }),
      });
      setAssetForm({ asset_code: "", name: "", category: "laptop", serial_number: "", notes: "" });
      setAssets(await api<AssetRecord[]>("/assets"));
      setNotice("Đã thêm tài sản vào danh mục.");
    } catch (cause) { setError(message(cause)); }
  }

  async function assignAsset(assetId: string) {
    const employeeId = assetAssignEmployeeId[assetId];
    if (!employeeId) return;
    setError("");
    try {
      await api<AssetRecord>(`/assets/${assetId}/handover`, {
        method: "POST",
        body: JSON.stringify({ employee_id: employeeId }),
      });
      setAssets(await api<AssetRecord[]>("/assets"));
      setNotice("Đã ghi nhận cấp phát tài sản.");
    } catch (cause) { setError(message(cause)); }
  }

  async function returnAsset(assetId: string) {
    setError("");
    try {
      await api<AssetRecord>(`/assets/${assetId}/return`, {
        method: "POST",
        body: JSON.stringify({ next_status: "in_stock" }),
      });
      setAssets(await api<AssetRecord[]>("/assets"));
      setNotice("Đã thu hồi tài sản về kho.");
    } catch (cause) { setError(message(cause)); }
  }

  async function addMcpServer(event: FormEvent) {
    event.preventDefault();
    try {
      const config: unknown = JSON.parse(mcpForm.config);
      await api("/mcp/servers", { method: "POST", body: JSON.stringify({ ...mcpForm, config }) });
      setMcpServers(await api<MCPServerRecord[]>("/mcp/servers"));
      setNotice("Đã thêm MCP server ở trạng thái tắt. Khám phá tool rồi duyệt từng tool trước khi bật.");
    } catch (cause) { setError(message(cause)); }
  }

  async function discoverMcp(id: string) {
    try {
      await api(`/mcp/servers/${id}/discover`, { method: "POST" });
      setMcpTools(await api<MCPToolRecord[]>("/mcp/tools"));
      setNotice("Đã cập nhật danh sách tool. Tool mới vẫn tắt cho tới khi được duyệt.");
    } catch (cause) { setError(message(cause)); }
  }

  async function toggleMcpServer(server: MCPServerRecord) {
    try {
      const enabled = !server.enabled;
      if (enabled && !window.confirm(`Bật kết nối MCP ${server.name}? Chỉ tool đã duyệt mới được gọi.`)) return;
      await api(`/mcp/servers/${server.id}`, { method: "PATCH", body: JSON.stringify({ enabled }) });
      setMcpServers(await api<MCPServerRecord[]>("/mcp/servers"));
    } catch (cause) { setError(message(cause)); }
  }

  async function approveMcpTool(tool: MCPToolRecord, enabled: boolean) {
    const readOnly = enabled && window.confirm(`Duyệt ${tool.local_name} như một tool chỉ đọc? Nếu tool có tác dụng phụ, hãy chọn Cancel để giữ tool tắt.`);
    if (enabled && !readOnly) return;
    try {
      await api(`/mcp/tools/${tool.id}/approval`, {
        method: "PUT",
        body: JSON.stringify({ enabled, required_permission: tool.required_permission,
          risk_level: "high", sensitivity: "high", requires_confirmation: !readOnly,
          read_only: readOnly }),
      });
      setMcpTools(await api<MCPToolRecord[]>("/mcp/tools"));
    } catch (cause) { setError(message(cause)); }
  }

  async function registerContractTemplate(event: FormEvent) {
    event.preventDefault();
    try {
      await api("/contract-templates", { method: "POST", body: JSON.stringify({ ...templateForm, placeholders: templateForm.placeholders.split(",").map((value) => value.trim()).filter(Boolean) }) });
      setContractTemplates(await api<ContractTemplateRecord[]>("/contract-templates"));
      setNotice("Đã đăng ký mẫu. Hãy đặt đúng tệp DOCX trong HR_AI/templates/contracts trên máy Desktop Agent.");
    } catch (cause) { setError(message(cause)); }
  }

  async function prepareContract(event: FormEvent) {
    event.preventDefault();
    try {
      const draft = await api<ContractDraftInfo>("/contracts/prepare", {
        method: "POST", body: JSON.stringify({ ...contractForm, end_date: contractForm.end_date || null }),
      });
      setContractDraft(draft);
    } catch (cause) { setError(message(cause)); }
  }

  async function confirmContract() {
    if (!contractDraft) return;
    if (!window.confirm(`Xác nhận tạo hợp đồng nháp ${contractDraft.contract_no} cho ${contractDraft.employee}?`)) return;
    try {
      await api(`/contracts/${contractDraft.draft_id}/confirm`, { method: "POST", body: JSON.stringify({ confirmation_hash: contractDraft.confirmation_hash }) });
      setContractDraft(null);
      setContractRows(await api<ContractRecord[]>("/contracts"));
      setNotice("Đã tạo hợp đồng nháp từ mẫu. Hệ thống không tự đánh dấu hợp đồng đã ký.");
    } catch (cause) { setError(message(cause)); }
  }

  async function markSigned(contract: ContractRecord) {
    if (!window.confirm(`Xác nhận HR đã đối chiếu hợp đồng ${contract.contract_no} đã ký bên ngoài hệ thống?`)) return;
    try {
      await api(`/contracts/${contract.id}/mark-signed`, { method: "POST", body: JSON.stringify({ confirmed: true }) });
      setContractRows(await api<ContractRecord[]>("/contracts"));
    } catch (cause) { setError(message(cause)); }
  }

  async function printContract(contract: ContractRecord) {
    if (!selectedPrinter) { setError("Chọn máy in trước."); return; }
    try {
      const prepared = await api<{ print_job_id: string; confirmation_hash: string; contract_no: string; printer_name: string; copies: number; message: string }>("/print/prepare", {
        method: "POST", body: JSON.stringify({ contract_id: contract.id, printer_name: selectedPrinter, copies: 1 }),
      });
      if (!window.confirm(`In 1 bản ${prepared.contract_no} bằng ${prepared.printer_name}? ${prepared.message}`)) return;
      await api(`/print/${prepared.print_job_id}/confirm`, { method: "POST", body: JSON.stringify({ confirmation_hash: prepared.confirmation_hash }) });
      setNotice("Đã gửi lệnh in; hệ thống chưa xác nhận giấy đã được in.");
    } catch (cause) { setError(message(cause)); }
  }

  if (!user) return <main className="login-screen"><form className="login-card" onSubmit={login}>
    <div className="brand-mark">HR</div><p className="eyebrow">LOCAL HR SYSTEM</p><h1>Đăng nhập</h1>
    <p className="muted">Bảng điều khiển nhân sự nội bộ</p>
    <label>Tên đăng nhập<input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required /></label>
    <label>Mật khẩu<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
    {error && <p className="error">{error}</p>}
    <button className="primary full" disabled={busy}>{busy ? "Đang đăng nhập…" : "Đăng nhập"}</button>
  </form></main>;

  const canWriteEmployees = user.role === "superadmin" || user.role === "hr";
  const employeePageCount = Math.max(1, Math.ceil(employeeTotal / 20));

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">HR</div><div><strong>OfficePilot</strong><small>HR AI Agent</small></div></div>
      <p className="nav-label">QUẢN LÝ</p>
      <button className={tab === "employees" ? "nav active" : "nav"} onClick={() => setTab("employees")}>◫ <span>Nhân viên</span></button>
      {user.role === "superadmin" && <button className={tab === "access" ? "nav active" : "nav"} onClick={() => setTab("access")}>⌘ <span>Vai trò & quyền</span></button>}
      <button className={tab === "departments" ? "nav active" : "nav"} onClick={() => setTab("departments")}>▦ <span>Phòng ban</span></button>
      <button className={tab === "vehicles" ? "nav active" : "nav"} onClick={() => setTab("vehicles")}>◈ <span>Xe & Vé tháng</span></button>
      <button className={tab === "assets" ? "nav active" : "nav"} onClick={() => setTab("assets")}>◩ <span>Tài sản</span></button>
      {["superadmin", "hr"].includes(user.role ?? "") && <button className={tab === "imports" ? "nav active" : "nav"} onClick={() => setTab("imports")}>⇧ <span>Import hồ sơ</span></button>}
      {user.role === "superadmin" && <button className={tab === "operations" ? "nav active" : "nav"} onClick={() => setTab("operations")}>◷ <span>Vận hành</span></button>}
      {user.role === "superadmin" && <button className={tab === "mcp" ? "nav active" : "nav"} onClick={() => setTab("mcp")}>⌘ <span>MCP</span></button>}
      {["superadmin", "hr", "ceo"].includes(user.role ?? "") && <button className={tab === "contracts" ? "nav active" : "nav"} onClick={() => setTab("contracts")}>▧ <span>Hợp đồng</span></button>}
      {["superadmin", "hr", "ceo"].includes(user.role ?? "") && <button className={tab === "desktop" ? "nav active" : "nav"} onClick={() => setTab("desktop")}>▣ <span>Tài liệu máy HR</span></button>}
      {["ceo", "deputy_director"].includes(user.role ?? "") && <button className={tab === "documents" ? "nav active" : "nav"} onClick={() => setTab("documents")}>▤ <span>Duyệt tài liệu</span></button>}
      {["superadmin", "hr"].includes(user.role ?? "") && <button className={tab === "verification" ? "nav active" : "nav"} onClick={() => setTab("verification")}>✉ <span>Xác minh email</span></button>}
      <div className="sidebar-foot"><span className="avatar">{user.username.slice(0, 1).toUpperCase()}</span><div className="user-meta"><strong>{user.username}</strong><small>{user.role ?? "Quản trị"}</small></div><button className="icon-button" title="Đăng xuất" onClick={logout}>↗</button></div>
    </aside>
    <main className="main">
      <header className="topbar"><div><p className="eyebrow">HR CORE / LOCAL DASHBOARD</p><h1>{tab === "employees" ? "Hồ sơ nhân viên" : tab === "access" ? "Vai trò & quyền" : tab === "documents" ? "Duyệt tài liệu" : tab === "verification" ? "Xác minh email" : tab === "desktop" ? "Tài liệu máy HR" : tab === "imports" ? "Import hồ sơ" : tab === "operations" ? "Vận hành hệ thống" : tab === "mcp" ? "Tích hợp MCP" : tab === "contracts" ? "Hợp đồng" : tab === "vehicles" ? "Xe & Vé gửi tháng" : tab === "assets" ? "Quản lý tài sản" : "Phòng ban"}</h1></div><div className="topbar-right"><span className="local-pill"><i /> Chạy cục bộ</span><span className="today">{new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium" }).format(new Date())}</span></div></header>
      {(error || notice) && <div className={error ? "flash error" : "flash success"}>{error || notice}<button onClick={() => { setError(""); setNotice(""); }}>×</button></div>}
      {tab === "employees" && <section>
        <div className="stats-row"><article className="stat-card"><span>Tổng nhân viên</span><strong>{employeeTotal}</strong><small>Hồ sơ trong hệ thống</small></article><article className="stat-card"><span>Đang làm việc</span><strong>{employees.filter((e) => e.status === "active").length}</strong><small>Trong trang hiện tại</small></article><article className="stat-card"><span>Phòng ban</span><strong>{departments.length}</strong><small>Đơn vị đã thiết lập</small></article></div>
        <div className="panel"><div className="panel-head"><div><h2>Danh sách nhân viên</h2><p className="muted">Tìm kiếm và cập nhật hồ sơ nhân sự</p></div>{canWriteEmployees && <button className="primary" onClick={() => { setEditingId(null); setEmployeeForm(emptyEmployee); setShowEmployeeForm(true); }}>＋ Thêm nhân viên</button>}</div>
          <div className="filters"><input placeholder="Tìm theo tên, mã nhân viên…" value={search} onChange={(e) => { setSearch(e.target.value); setEmployeePage(1); }} /><select aria-label="Lọc phòng ban" value={departmentFilter} onChange={(e) => { setDepartmentFilter(e.target.value); setEmployeePage(1); }}><option value="">Tất cả phòng ban</option>{departments.map((department) => <option key={department.id} value={department.id}>{department.name}</option>)}</select><select aria-label="Lọc trạng thái" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setEmployeePage(1); }}><option value="">Mọi trạng thái</option><option value="active">Đang làm việc</option><option value="on_leave">Đang nghỉ</option><option value="terminated">Đã nghỉ việc</option></select><span>{employeeTotal} kết quả</span></div>
          {detailEmployee && <div className="history-panel"><div className="panel-head"><div><h2>{detailEmployee.full_name}</h2><p className="muted">{detailEmployee.employee_code} · Chi tiết hồ sơ</p></div><button className="secondary" onClick={() => setDetailEmployee(null)}>Đóng</button></div><div className="detail-tabs">{[["info", "Thông tin"], ["contracts", "Hợp đồng"], ["leave", "Phép"], ["salary", "Lương"], ["telegram", "Kênh chat"], ["history", "Lịch sử"]].map(([key, label]) => <button key={key} className={detailTab === key ? "active" : ""} onClick={() => selectEmployeeDetailTab(key)}>{label}</button>)}</div>{detailTab === "info" && <div className="detail-fields">{[["Mã nhân viên", detailEmployee.employee_code], ["Họ và tên", detailEmployee.full_name], ["Ngày sinh", formatDate(detailEmployee.dob)], ["Giới tính", detailEmployee.gender], ["Email công việc", detailEmployee.work_email], ["Email cá nhân", detailEmployee.personal_email], ["Điện thoại", detailEmployee.phone], ["Phòng ban", departments.find((item) => item.id === detailEmployee.department_id)?.name], ["Chức danh", detailEmployee.position], ["Ngày vào làm", formatDate(detailEmployee.hire_date)], ["Ngày nghỉ", formatDate(detailEmployee.termination_date)], ["CCCD", detailEmployee.national_id], ["Địa chỉ", detailEmployee.address], ["Ghi chú", detailEmployee.notes]].map(([label, value]) => <div key={label}><small>{label}</small><strong>{value || "—"}</strong></div>)}</div>}{detailTab === "contracts" && <div className="table-wrap"><table><thead><tr><th>SỐ HỢP ĐỒNG</th><th>LOẠI</th><th>THỜI HẠN</th><th>CHỨC DANH</th><th>TRẠNG THÁI</th><th>TỆP</th></tr></thead><tbody>{employeeContracts.map((item) => <tr key={item.id}><td>{item.contract_no}</td><td>{item.contract_type}</td><td>{formatDate(item.start_date)} – {formatDate(item.end_date)}</td><td>{item.position ?? "—"}</td><td>{item.status}</td><td>{item.has_file ? "Có" : "Không"}</td></tr>)}{!employeeContracts.length && <tr><td colSpan={6} className="empty">Chưa có dữ liệu hợp đồng.</td></tr>}</tbody></table></div>}{detailTab === "leave" && <><div className="table-wrap"><table><thead><tr><th>NĂM</th><th>ĐƯỢC HƯỞNG</th><th>ĐÃ DÙNG</th><th>CÒN LẠI</th></tr></thead><tbody>{leaveBalances.map((item) => <tr key={item.year}><td>{item.year}</td><td>{item.entitled_days}</td><td>{item.used_days}</td><td>{item.remaining_days}</td></tr>)}{!leaveBalances.length && <tr><td colSpan={4} className="empty">Chưa có dữ liệu phép.</td></tr>}</tbody></table></div><div className="table-wrap"><table><thead><tr><th>KỲ NGHỈ</th><th>SỐ NGÀY</th><th>TRẠNG THÁI</th><th>THÔNG BÁO</th></tr></thead><tbody>{employeeLeaveRequests.map((item) => <tr key={item.id}><td>{formatDate(item.start_date)} – {formatDate(item.end_date)} ({item.start_session}/{item.end_session})</td><td>{item.days}</td><td>{item.status}</td><td>{item.notification_status}</td></tr>)}{!employeeLeaveRequests.length && <tr><td colSpan={4} className="empty">Chưa có đơn nghỉ.</td></tr>}</tbody></table></div></>}{detailTab === "salary" && <div className="table-wrap"><table><thead><tr><th>HIỆU LỰC TỪ</th><th>LƯƠNG CƠ BẢN</th><th>PHỤ CẤP</th><th>TIỀN TỆ</th></tr></thead><tbody>{compensations.map((item) => <tr key={item.id}><td>{formatDate(item.effective_from)}</td><td>{formatMoney(item.base_salary, item.currency)}</td><td>{Object.entries(item.allowances).map(([name, amount]) => `${name}: ${formatMoney(amount, item.currency)}`).join(" · ") || "—"}</td><td>{item.currency}</td></tr>)}{!compensations.length && <tr><td colSpan={4} className="empty">Chưa có dữ liệu lương hoặc bạn chưa được cấp quyền.</td></tr>}</tbody></table></div>}{detailTab === "telegram" && <div className="detail-status"><h3>Telegram</h3><p>{telegramLinked === null ? "Đang tải…" : telegramLinked ? "Đã liên kết Telegram" : "Chưa liên kết Telegram"}</p>{user.role === "superadmin" && <div className="button-row"><button className="primary" onClick={createTelegramLinkCode}>Tạo mã Telegram</button>{telegramLinked && <button className="secondary" onClick={unlinkTelegram}>Gỡ liên kết</button>}</div>}{telegramLinkCode && <div className="link-code"><strong>{telegramLinkCode.code}</strong><span>Hết hạn: {formatTimestamp(telegramLinkCode.expires_at)}</span><p>Nhân viên gửi mã này trong chat riêng bằng lệnh <code>/link {telegramLinkCode.code}</code>.</p></div>}<h3 className="channel-heading">Discord</h3><p>{discordLinked === null ? "Đang tải…" : discordLinked ? "Đã liên kết Discord" : "Chưa liên kết Discord"}</p>{user.role === "superadmin" && <div className="button-row"><button className="primary" onClick={createDiscordLinkCode}>Tạo mã Discord</button>{discordLinked && <button className="secondary" onClick={unlinkDiscord}>Gỡ liên kết</button>}</div>}{discordLinkCode && <div className="link-code"><strong>{discordLinkCode.code}</strong><span>Hết hạn: {formatTimestamp(discordLinkCode.expires_at)}</span><p>Nhân viên gửi mã này trong Discord Direct Message bằng <code>/link {discordLinkCode.code}</code>.</p></div>}</div>}{detailTab === "history" && <div className="table-wrap"><table><thead><tr><th>THỜI ĐIỂM</th><th>TRƯỜNG</th><th>GIÁ TRỊ CŨ</th><th>GIÁ TRỊ MỚI</th><th>NGƯỜI SỬA</th></tr></thead><tbody>{employeeHistory.map((item, index) => <tr key={`${item.changed_at}-${item.field_name}-${index}`}><td>{formatTimestamp(item.changed_at)}</td><td>{item.field_name}</td><td>{item.old_value ?? "—"}</td><td>{item.new_value ?? "—"}</td><td>{item.changed_by_username ?? item.changed_by}</td></tr>)}{!employeeHistory.length && <tr><td colSpan={5} className="empty">Chưa có thay đổi được ghi nhận.</td></tr>}</tbody></table></div>}</div>}
          <div className="table-wrap"><table><thead><tr><th>NHÂN VIÊN</th><th>PHÒNG BAN</th><th>CHỨC DANH</th><th>NGÀY VÀO LÀM</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>
            {employees.map((employee) => <tr key={employee.id}><td><div className="employee-cell"><span className="avatar pale">{employee.full_name.slice(0, 1).toUpperCase()}</span><div><strong>{employee.full_name}</strong><small>{employee.employee_code} · {employee.work_email ?? "Chưa có email"}</small></div></div></td><td>{departments.find((d) => d.id === employee.department_id)?.name ?? "—"}</td><td>{employee.position ?? "—"}</td><td>{formatDate(employee.hire_date)}</td><td><span className={`status ${employee.status}`}>{statusLabel(employee.status)}</span></td><td className="actions"><button onClick={() => openEmployeeDetails(employee)}>Chi tiết</button>{canWriteEmployees && <><button onClick={() => editEmployee(employee)}>Sửa</button>{employee.status !== "terminated" && <button className="danger-link" onClick={() => terminateEmployee(employee)}>Nghỉ việc</button>}</>}</td></tr>)}
            {!employees.length && <tr><td colSpan={6} className="empty">Chưa có hồ sơ phù hợp.</td></tr>}
          </tbody></table></div>
          <div className="pagination"><span>Trang {employeePage} / {employeePageCount}</span><div><button className="secondary" disabled={employeePage <= 1} onClick={() => setEmployeePage((page) => Math.max(1, page - 1))}>Trước</button><button className="secondary" disabled={employeePage >= employeePageCount} onClick={() => setEmployeePage((page) => Math.min(employeePageCount, page + 1))}>Tiếp</button></div></div>
        </div>
      </section>}
      {tab === "access" && user.role === "superadmin" && <section className="access-grid">
        <div className="panel"><div className="panel-head"><div><h2>Tài khoản</h2><p className="muted">Gán một vai trò chính cho mỗi tài khoản</p></div></div>
          <form className="user-create" onSubmit={addUser}><input placeholder="Tên đăng nhập" value={newUsername} onChange={(e) => setNewUsername(e.target.value)} minLength={3} required /><input type="password" placeholder="Mật khẩu (tối thiểu 12 ký tự)" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} minLength={12} required /><select value={newRoleId} onChange={(e) => setNewRoleId(e.target.value)}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select><select value={newEmployeeId} onChange={(e) => setNewEmployeeId(e.target.value)}><option value="">Tài khoản kỹ thuật</option>{employees.map((e) => <option key={e.id} value={e.id}>{e.employee_code} · {e.full_name}</option>)}</select><input placeholder="Discord User ID (tuỳ chọn)" inputMode="numeric" pattern="[0-9]*" value={newDiscordId} onChange={(e) => setNewDiscordId(e.target.value)} /><button className="primary">Tạo tài khoản</button></form>
          <div className="table-wrap"><table><thead><tr><th>TÀI KHOẢN</th><th>VAI TRÒ</th><th>DISCORD ID</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{users.map((item) => <tr key={item.id}><td><strong>{item.dashboard_username ?? "Telegram user"}</strong></td><td><select value={item.role_id ?? ""} onChange={(e) => changeUserRole(item, e.target.value)}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></td><td><div className="discord-cell"><input aria-label={`Discord ID cho ${item.dashboard_username ?? item.id}`} placeholder="Chưa gán" inputMode="numeric" value={discordDrafts[item.id] ?? item.discord_user_id ?? ""} onChange={(e) => setDiscordDrafts((current) => ({ ...current, [item.id]: e.target.value }))} /><button className="secondary" type="button" onClick={() => saveUserDiscord(item)}>Lưu</button></div></td><td><span className={`status ${item.is_active ? "active" : "terminated"}`}>{item.is_active ? "Hoạt động" : "Đã khóa"}</span></td><td><button className="danger-link" onClick={() => changeUserActive(item)}>{item.is_active ? "Khóa" : "Mở khóa"}</button></td></tr>)}</tbody></table></div>
        </div>
        <div className="panel"><div className="panel-head"><div><h2>Ma trận quyền</h2><p className="muted">Vai trò được cấu hình độc lập</p></div><div className="button-row"><button className="secondary" onClick={restoreRoleDefaults}>Mặc định</button><button className="primary" onClick={saveRolePermissions}>Lưu quyền</button></div></div>
          <select className="role-select" value={selectedRole} onChange={(e) => setSelectedRole(e.target.value)}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select>
          <div className="permission-list">{permissions.map((permission) => {
            const grant = grants.find((item) => item.permission_code === permission.code);
            const scopes = permission.scope_type.includes("/") ? permission.scope_type.split("/") : [permission.scope_type];
            return <div className="permission-row" key={permission.code}><label className="permission-check"><input type="checkbox" checked={Boolean(grant)} onChange={(e) => toggleGrant(permission, e.target.checked)} /><span><strong>{permission.code}</strong><small>{permission.description}</small></span></label><span className={`risk ${permission.risk_level}`}>{permission.risk_level}</span>{grant && scopes.length > 1 && <select value={grant.scope} onChange={(e) => setGrantScope(permission.code, e.target.value)}>{scopes.map((scope) => <option key={scope}>{scope}</option>)}</select>}</div>;
          })}</div>
        </div>
        <div className="panel scope-panel"><div className="panel-head"><div><h2>Phạm vi phòng ban</h2><p className="muted">Chọn phòng ban người dùng được xem khi quyền có scope department.</p></div></div><select value={scopeUserId} onChange={(e) => selectScopeUser(e.target.value)}><option value="">Chọn tài khoản…</option>{users.map((item) => <option key={item.id} value={item.id}>{item.dashboard_username}</option>)}</select>{scopeUserId && <><div className="scope-department-list">{departments.map((department) => <label key={department.id}><input type="checkbox" checked={scopeDepartmentIds.includes(department.id)} onChange={(e) => setScopeDepartmentIds((current) => e.target.checked ? [...current, department.id] : current.filter((id) => id !== department.id))} /><span><strong>{department.name}</strong><small>{department.id}</small></span></label>)}{!departments.length && <p className="empty">Chưa có phòng ban.</p>}</div><button className="primary" onClick={saveScopeDepartments}>Lưu phạm vi</button></>}</div>
        <div className="panel scope-panel">
          <div className="panel-head"><div><h2>Override theo người dùng</h2><p className="muted">Cấp hoặc từ chối một quyền riêng, có thể đặt hạn dùng.</p></div></div>
          <form className="user-create" onSubmit={saveOverride}>
            <select value={overrideUserId} onChange={(e) => setOverrideUserId(e.target.value)} required><option value="">Chọn tài khoản</option>{users.map((item) => <option key={item.id} value={item.id}>{item.dashboard_username}</option>)}</select>
            <select value={overridePermission} onChange={(e) => { const code = e.target.value; setOverridePermission(code); const permission = permissions.find((item) => item.code === code); if (permission) setOverrideScope(defaultScope(permission.scope_type)); }} required><option value="">Chọn quyền</option>{permissions.map((item) => <option key={item.code} value={item.code}>{item.code}</option>)}</select>
            <select value={overrideEffect} onChange={(e) => setOverrideEffect(e.target.value)}><option value="grant">Cấp quyền</option><option value="deny">Từ chối quyền</option></select>
            <select value={overrideScope} onChange={(e) => setOverrideScope(e.target.value)}>{(permissions.find((item) => item.code === overridePermission)?.scope_type.includes("/") ? permissions.find((item) => item.code === overridePermission)!.scope_type.split("/") : [permissions.find((item) => item.code === overridePermission)?.scope_type ?? "none"]).map((scope) => <option key={scope}>{scope}</option>)}</select>
            <input type="datetime-local" value={overrideExpiry} onChange={(e) => setOverrideExpiry(e.target.value)} />
            <button className="primary">Lưu override</button>
          </form>
          <button className="secondary" onClick={loadEffectivePermissions} disabled={!overrideUserId}>Xem quyền hiệu lực</button>
          {effectivePermissions.length > 0 && <div className="table-wrap"><table><thead><tr><th>QUYỀN</th><th>KẾT QUẢ</th><th>LÝ DO</th><th>SCOPE</th></tr></thead><tbody>{effectivePermissions.map((item) => <tr key={item.permission_code}><td>{item.permission_code}</td><td>{item.allowed ? "Cho phép" : "Từ chối"}</td><td>{item.reason}</td><td>{item.effective_scope ?? "—"}</td></tr>)}</tbody></table></div>}
        </div>
      </section>}
      {tab === "documents" && <section className="panel">
        <div className="panel-head">
          <div><h2>Tài liệu chờ duyệt</h2><p className="muted">Chỉ tài liệu đã duyệt mới xuất hiện trong tra cứu HR.</p></div>
          <button className="secondary" onClick={() => Promise.all([api<DocumentRecord[]>("/documents?status=pending"), api<DocumentConflictRecord[]>("/documents/conflicts/list?status=open")]).then(([pendingDocuments, conflicts]) => { setDocuments(pendingDocuments); setDocumentConflicts(conflicts); }).catch((cause: unknown) => setError(message(cause)))}>Làm mới</button>
        </div>
        {documentPreview && <div className="history-panel"><div className="panel-head"><h3>{documentPreview.title}</h3><button className="secondary" onClick={() => setDocumentPreview(null)}>Đóng</button></div><pre className="document-preview">{documentPreview.content}</pre></div>}
        <h2>Xung đột phiên bản tài liệu</h2><p className="muted">Tự động phát hiện cùng số hiệu hoặc tiêu đề chính xác. Hệ thống không tự chọn tài liệu hiệu lực; người có quyền phải xem nội dung và quyết định.</p>
        {documentConflictDetail && <div className="history-panel"><div className="panel-head"><h3>So sánh nội dung tài liệu</h3><button className="secondary" onClick={() => setDocumentConflictDetail(null)}>Đóng</button></div><p className="muted">Các điểm dưới đây là phát hiện có bằng chứng của AI để HR đối chiếu; AI không chọn tài liệu có hiệu lực.</p>{Array.isArray(documentConflictDetail.differences.differences) && (documentConflictDetail.differences.differences as ConflictPoint[]).map((point, index) => <article className="history-panel" key={`${point.topic}-${index}`}><h4>{point.topic} · {point.severity} · {point.relation}</h4><div className="conflict-columns"><div><strong>A: {point.claim_a}</strong><p>“{point.evidence_a}”</p><small>{point.citation_a}</small></div><div><strong>B: {point.claim_b}</strong><p>“{point.evidence_b}”</p><small>{point.citation_b}</small></div></div></article>)}{documentConflictDetail.differences.comparison_pending === true && <p className="muted">Phân tích tự động chưa hoàn tất. Hãy so sánh nguyên văn hai tài liệu bên dưới.</p>}<div className="conflict-columns"><article><h4>{documentConflictDetail.document_a.title} · {documentConflictDetail.document_a.version ?? "chưa có phiên bản"}</h4><p className="muted">Hiệu lực từ {formatDate(documentConflictDetail.document_a.effective_from)}</p><pre className="document-preview">{documentConflictDetail.document_a.content}</pre></article><article><h4>{documentConflictDetail.document_b.title} · {documentConflictDetail.document_b.version ?? "chưa có phiên bản"}</h4><p className="muted">Hiệu lực từ {formatDate(documentConflictDetail.document_b.effective_from)}</p><pre className="document-preview">{documentConflictDetail.document_b.content}</pre></article></div><div className="button-row"><button className="primary" onClick={() => { if (window.confirm("Xác nhận áp dụng tài liệu A và đưa tài liệu B thành superseded?")) void decideDocumentConflict(documentConflictDetail.id, "apply_a"); }}>Áp dụng tài liệu A</button><button className="primary" onClick={() => { if (window.confirm("Xác nhận áp dụng tài liệu B và đưa tài liệu A thành superseded?")) void decideDocumentConflict(documentConflictDetail.id, "apply_b"); }}>Áp dụng tài liệu B</button><button className="danger-link" onClick={() => { if (window.confirm("Xác nhận từ chối tài liệu B mới?")) void decideDocumentConflict(documentConflictDetail.id, "reject_b"); }}>Từ chối tài liệu B</button></div></div>}
        <div className="table-wrap"><table><thead><tr><th>SỐ HIỆU / TIÊU ĐỀ</th><th>TÀI LIỆU ĐANG HIỆU LỰC</th><th>TÀI LIỆU MỚI</th><th>PHÁT HIỆN</th><th></th></tr></thead><tbody>{documentConflicts.map((conflict) => <tr key={conflict.id}><td>{conflict.document_a.document_no ?? conflict.document_a.title}</td><td>{conflict.document_a.version ?? "—"} · {conflict.document_a.status}</td><td>{conflict.document_b.version ?? "—"} · {conflict.document_b.status}</td><td>{formatDate(conflict.created_at)}</td><td><button onClick={() => api<DocumentConflictDetail>(`/documents/conflicts/${conflict.id}`).then(setDocumentConflictDetail).catch((cause: unknown) => setError(message(cause)))}>So sánh</button></td></tr>)}{!documentConflicts.length && <tr><td colSpan={5} className="empty">Không có xung đột chờ quyết định.</td></tr>}</tbody></table></div>
        <h2>Tài liệu chờ duyệt</h2>
        <div className="table-wrap"><table><thead><tr><th>TÀI LIỆU</th><th>NGUỒN</th><th>NGÀY TẢI</th><th>HIỆU LỰC</th><th>THAO TÁC</th></tr></thead>
          <tbody>{documents.map((document) => <tr key={document.id}>
            <td><strong>{document.title}</strong><small>{[document.document_no, document.version].filter(Boolean).join(" · ")}</small></td>
            <td>{document.source_name}</td><td>{formatDate(document.created_at)}</td>
            <td>{formatDate(document.effective_from)} – {formatDate(document.effective_to)}</td>
            <td className="actions"><button onClick={() => api<{ title: string; content: string }>(`/documents/${document.id}`).then(setDocumentPreview).catch((cause: unknown) => setError(message(cause)))}>Xem</button><button onClick={() => reviewDocument(document.id, "active")}>Duyệt</button><button className="danger-link" onClick={() => reviewDocument(document.id, "disputed")}>Cần xem</button></td>
          </tr>)}{!documents.length && <tr><td colSpan={5} className="empty">Không có tài liệu chờ duyệt.</td></tr>}</tbody>
        </table></div>
      </section>}
      {tab === "contracts" && <section className="panel">
        <div className="panel-head"><div><h2>Mẫu hợp đồng</h2><p className="muted">Chỉ điền dữ liệu từ hồ sơ đã có. Không tự sinh điều khoản. Mẫu phải là DOCX do HR cung cấp.</p></div></div>
        <form className="form-grid" onSubmit={registerContractTemplate}><label>Tên mẫu<input value={templateForm.name} onChange={(e) => setTemplateForm({ ...templateForm, name: e.target.value })} required /></label><label>Loại<select value={templateForm.contract_type} onChange={(e) => setTemplateForm({ ...templateForm, contract_type: e.target.value })}><option value="probation">Thử việc</option><option value="fixed_term">Có thời hạn</option><option value="indefinite">Không xác định thời hạn</option></select></label><label>Phiên bản<input type="number" min={1} value={templateForm.version} onChange={(e) => setTemplateForm({ ...templateForm, version: Number(e.target.value) })} /></label><label>Tên tệp DOCX<input value={templateForm.file_name} onChange={(e) => setTemplateForm({ ...templateForm, file_name: e.target.value })} placeholder="mau_thu_viec.docx" pattern="[A-Za-z0-9._-]+\\.docx" required /></label><label className="wide-field">Placeholder bắt buộc, phân tách bằng dấu phẩy<textarea value={templateForm.placeholders} onChange={(e) => setTemplateForm({ ...templateForm, placeholders: e.target.value })} /></label><button className="primary">Đăng ký mẫu</button></form>
        <div className="table-wrap"><table><thead><tr><th>MẪU</th><th>LOẠI</th><th>PHIÊN BẢN</th><th>PLACEHOLDER</th></tr></thead><tbody>{contractTemplates.map((item) => <tr key={item.id}><td>{item.name}</td><td>{item.contract_type}</td><td>{item.version}</td><td>{item.placeholders.join(", ")}</td></tr>)}{!contractTemplates.length && <tr><td colSpan={4} className="empty">Chưa đăng ký mẫu.</td></tr>}</tbody></table></div>
        <h2>Tạo hợp đồng nháp</h2><form className="form-grid" onSubmit={prepareContract}><label>Nhân viên<select value={contractForm.employee_id} onChange={(e) => setContractForm({ ...contractForm, employee_id: e.target.value })} required><option value="">Chọn nhân viên…</option>{employees.filter((e) => e.status === "active").map((employee) => <option key={employee.id} value={employee.id}>{employee.employee_code} · {employee.full_name}</option>)}</select></label><label>Mẫu<select value={contractForm.template_id} onChange={(e) => setContractForm({ ...contractForm, template_id: e.target.value })} required><option value="">Chọn mẫu…</option>{contractTemplates.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}</select></label><label>Ngày bắt đầu<input type="date" value={contractForm.start_date} onChange={(e) => setContractForm({ ...contractForm, start_date: e.target.value })} required /></label><label>Ngày kết thúc<input type="date" value={contractForm.end_date} onChange={(e) => setContractForm({ ...contractForm, end_date: e.target.value })} /></label><button className="primary">Tạo bản xem trước</button></form>
        {contractDraft && <div className="history-panel"><h3>Xác nhận hợp đồng</h3><p>{contractDraft.contract_no} · {contractDraft.employee} · {contractDraft.contract_type}</p><p>{formatDate(contractDraft.start_date)} – {formatDate(contractDraft.end_date)}</p><p className="muted">Payload này đã lưu, hết hạn {formatTimestamp(contractDraft.expires_at)}. Xác nhận sẽ sinh tệp DOCX đúng theo dữ liệu đã xem trước.</p><button className="primary" onClick={confirmContract}>Xác nhận & tạo DOCX</button><button className="secondary" onClick={() => setContractDraft(null)}>Hủy</button></div>}
        <div className="panel-head"><div><h2>Hợp đồng đã ghi nhận</h2><p className="muted">Đánh dấu active chỉ sau khi HR xác nhận đã ký ngoài hệ thống.</p></div><div className="button-row"><button className="secondary" onClick={() => api<string[]>("/print/printers").then((items) => { setPrinters(items); setSelectedPrinter(items[0] ?? ""); }).catch((cause: unknown) => setError(message(cause)))}>Nạp máy in</button><select value={selectedPrinter} onChange={(e) => setSelectedPrinter(e.target.value)}><option value="">Chọn máy in</option>{printers.map((name) => <option key={name}>{name}</option>)}</select></div></div>
        <div className="table-wrap"><table><thead><tr><th>SỐ HỢP ĐỒNG</th><th>NHÂN VIÊN</th><th>LOẠI</th><th>THỜI HẠN</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{contractRows.map((item) => <tr key={item.id}><td>{item.contract_no}</td><td>{item.employee_name}</td><td>{item.contract_type}</td><td>{formatDate(item.start_date)} – {formatDate(item.end_date)}</td><td>{item.status}</td><td>{item.status === "draft" && <button onClick={() => markSigned(item)}>Xác nhận đã ký</button>}{item.has_file && <button onClick={() => printContract(item)}>In…</button>}</td></tr>)}{!contractRows.length && <tr><td colSpan={6} className="empty">Chưa có hợp đồng.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "imports" && <section className="panel">
        <div className="panel-head"><div><h2>Nhập dữ liệu nhân viên</h2><p className="muted">CSV hoặc Google Sheets, tối đa 10 MB và 10.000 dòng. Chỉ tạo hồ sơ mới; không ghi đè dữ liệu hiện có.</p></div></div>
        <div className="form-grid"><label>Mapping đã lưu<select value={importMappingName} onChange={(event) => { const item = savedImportMappings.find((row) => row.name === event.target.value); setImportMappingName(event.target.value); if (item) setImportMappingText(JSON.stringify(item.mapping, null, 2)); }}><option value="">Không dùng mapping đã lưu</option>{savedImportMappings.map((item) => <option key={item.id} value={item.name}>{item.name}</option>)}</select></label><label>Tên mapping mới<input value={importMappingName} onChange={(event) => setImportMappingName(event.target.value)} placeholder="Nguồn HR 2026" /></label><label className="wide-field">JSON cột nguồn → trường đích<textarea rows={5} value={importMappingText} onChange={(event) => setImportMappingText(event.target.value)} placeholder={'{\n  "Mã NV": "employee_code",\n  "Họ và tên": "full_name"\n}'} /></label><button type="button" className="secondary" disabled={!importMappingName.trim()} onClick={() => void saveImportMapping()}>Lưu mapping</button></div>
        <form className="inline-form" onSubmit={inspectImport}><input type="file" accept=".csv,text/csv" onChange={(event) => { setImportFile(event.target.files?.[0] ?? null); setImportPreview(null); setImportContentB64(""); }} required /><button className="primary" disabled={!importFile}>Kiểm tra CSV</button></form>
        <form className="form-grid" onSubmit={inspectGoogleSheet}><label>ID Google Spreadsheet<input value={sheetSource.spreadsheet_id} onChange={(event) => { setSheetSource({ ...sheetSource, spreadsheet_id: event.target.value }); setImportPreview(null); setImportContentB64(""); }} pattern="[A-Za-z0-9_-]{20,100}" required /></label><label>Phạm vi ô<input value={sheetSource.range} onChange={(event) => { setSheetSource({ ...sheetSource, range: event.target.value }); setImportPreview(null); setImportContentB64(""); }} placeholder="NhanSu!A1:O10000" required /></label><button className="secondary">Đọc Sheet & xem trước</button></form>
        <p className="muted">Không dùng mapping thì header phải trùng tên trường đích. Khi dùng mapping, cần ánh xạ ít nhất <code>employee_code</code> và <code>full_name</code>; mỗi trường đích chỉ được dùng một lần.</p>
        {importPreview && !importPreview.duplicate && <div className="history-panel"><h3>{importPreview.valid_rows} dòng hợp lệ / {importPreview.total_rows} dòng</h3><div className="table-wrap"><table><thead><tr><th>MÃ NHÂN VIÊN</th><th>HỌ TÊN</th></tr></thead><tbody>{importPreview.preview.map((row, index) => <tr key={`${row.employee_code}-${index}`}><td>{row.employee_code}</td><td>{row.full_name}</td></tr>)}</tbody></table></div>{importPreview.errors.length > 0 && <><h3>Dòng cần sửa</h3><ul>{importPreview.errors.map((item, index) => <li key={`${item.row}-${index}`}>Dòng {item.row}: {item.message}</li>)}</ul></>}{importPreview.valid_rows > 0 && importPreview.errors.length === 0 && <button className="primary" onClick={commitImport}>Xác nhận import {importPreview.valid_rows} hồ sơ</button>}</div>}
      </section>}
      {tab === "operations" && <section className="panel">
        <div className="panel-head"><div><h2>Tình trạng dịch vụ</h2><p className="muted">Heartbeat quá 2 phút được đánh dấu không khả dụng. Thành phần chưa gửi heartbeat hiện là chưa rõ trạng thái.</p></div><div className="button-row"><button className="secondary" onClick={() => Promise.all([api<ComponentState[]>("/system/components"), api<IncidentRecord[]>("/incidents"), api<BackupRecord[]>("/backups"), api<Record<string, { path?: string; source?: "default" | "database" }>>("/settings")]).then(([c, i, b, s]) => { setComponents(c); setIncidents(i); setBackups(b); if (s.desktop_agent_root?.path) { setSandboxRoot(s.desktop_agent_root.path); setSandboxRootInput(s.desktop_agent_root.path); setSandboxRootSource(s.desktop_agent_root.source === "database" ? "database" : "default"); } }).catch((cause: unknown) => setError(message(cause)))}>Làm mới</button><button className="primary" onClick={requestBackup}>Sao lưu ngay</button></div></div>
        <div className="stats-row">{components.map((item) => <article className="stat-card" key={item.component}><span>{item.component.replaceAll("_", " ")}</span><strong>{item.status}</strong><small>{item.last_seen_at ? formatTimestamp(item.last_seen_at) : "Chưa có heartbeat"}</small></article>)}</div>
        <h2>Thư mục Sandbox (Desktop Agent)</h2>
        <p className="muted">Đường dẫn gốc trên máy chạy Desktop Agent. Không chấp nhận toàn bộ ổ đĩa như <code>D:/</code> hoặc <code>/</code>; luôn dùng thư mục riêng như <code>D:/HR_Agent_Box</code> hoặc <code>/tmp/hr-agent-box</code>.</p>
        <form className="inline-form" onSubmit={saveSandboxRoot}>
          <input value={sandboxRootInput} onChange={(e) => setSandboxRootInput(e.target.value)} placeholder="D:/HR_Agent_Box" required />
          <button className="primary" disabled={savingSandboxRoot || !sandboxRootInput.trim()}>{savingSandboxRoot ? "Đang lưu..." : "Lưu thư mục Sandbox"}</button>
        </form>
        <p className="muted">Đang áp dụng: <code>{sandboxRoot}</code> ({sandboxRootSource === "database" ? "lưu từ Dashboard" : "mặc định / biến môi trường"})</p>
        <h2>Sự cố</h2><div className="table-wrap"><table><thead><tr><th>MỨC ĐỘ</th><th>DỊCH VỤ</th><th>SỰ CỐ</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{incidents.map((item) => <tr key={item.id}><td>{item.severity}</td><td>{item.component}</td><td>{item.title}<small>{item.details ?? ""}</small></td><td>{item.status} · {item.occurrence_count} lần</td><td>{item.status === "open" ? <button onClick={() => setIncidentStatus(item.id, "acknowledged")}>Đã nhận</button> : item.status === "acknowledged" ? <button onClick={() => setIncidentStatus(item.id, "resolved")}>Đã xử lý</button> : null}</td></tr>)}{!incidents.length && <tr><td colSpan={5} className="empty">Chưa ghi nhận sự cố.</td></tr>}</tbody></table></div>
        <h2>Lịch sử sao lưu</h2><div className="table-wrap"><table><thead><tr><th>BẮT ĐẦU</th><th>TRẠNG THÁI</th><th>DUNG LƯỢNG</th><th>MÃ LỖI</th></tr></thead><tbody>{backups.map((item) => <tr key={item.id}><td>{formatTimestamp(item.started_at)}</td><td>{item.status}</td><td>{item.size_bytes ? `${Math.round(item.size_bytes / 1024 / 1024)} MB` : "—"}</td><td>{item.error_code ?? "—"}</td></tr>)}{!backups.length && <tr><td colSpan={4} className="empty">Chưa có bản sao lưu.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "mcp" && <section className="panel">
        <div className="panel-head"><div><h2>MCP server</h2><p className="muted">Mặc định tắt. Chỉ dùng endpoint nội bộ/được tin cậy; không nhập token trực tiếp vào cấu hình.</p></div></div>
        <form className="form-grid" onSubmit={addMcpServer}><label>Tên server<input value={mcpForm.name} onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })} pattern="[A-Za-z0-9_-]{2,100}" required /></label><label>Transport<select value={mcpForm.transport} onChange={(e) => setMcpForm({ ...mcpForm, transport: e.target.value })}><option value="streamable_http">Streamable HTTP</option><option value="sse">SSE</option><option value="stdio">stdio (chỉ command allowlist)</option></select></label><label>Chính sách dữ liệu<select value={mcpForm.data_policy} onChange={(e) => setMcpForm({ ...mcpForm, data_policy: e.target.value })}><option value="local_only">local_only</option><option value="allow_cloud">allow_cloud</option></select></label><label className="wide-field">Cấu hình JSON<textarea rows={6} value={mcpForm.config} onChange={(e) => setMcpForm({ ...mcpForm, config: e.target.value })} /></label><button className="primary">Thêm server tắt</button></form>
        <div className="table-wrap"><table><thead><tr><th>SERVER</th><th>TRANSPORT</th><th>DATA POLICY</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{mcpServers.map((server) => <tr key={server.id}><td>{server.name}</td><td>{server.transport}</td><td>{server.data_policy}</td><td>{server.status}</td><td><button onClick={() => discoverMcp(server.id)}>Khám phá</button><button onClick={() => toggleMcpServer(server)}>{server.enabled ? "Tắt" : "Bật"}</button></td></tr>)}{!mcpServers.length && <tr><td colSpan={5} className="empty">Chưa cấu hình MCP server.</td></tr>}</tbody></table></div>
        <h2>Duyệt từng tool</h2><p className="muted">Định nghĩa thay đổi sẽ tự thu hồi duyệt. Tool chỉ được đưa vào Agent Runtime khi đã bật server, cấp quyền trong ma trận RBAC và được xác nhận chỉ đọc.</p><div className="table-wrap"><table><thead><tr><th>TOOL</th><th>MÔ TẢ</th><th>QUYỀN</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{mcpTools.map((tool) => <tr key={tool.id}><td><code>{tool.local_name}</code></td><td>{tool.description}</td><td><code>{tool.required_permission}</code></td><td>{tool.approved ? "Đã duyệt" : "Chờ duyệt"} · {tool.enabled ? "Bật" : "Tắt"}</td><td><button onClick={() => approveMcpTool(tool, !tool.enabled)}>{tool.enabled ? "Thu hồi" : "Duyệt chỉ đọc & bật"}</button></td></tr>)}{!mcpTools.length && <tr><td colSpan={5} className="empty">Chưa khám phá tool nào.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "verification" && <section className="panel">
        <div className="panel-head"><div><h2>Email cần xác minh</h2><p className="muted">Email không đáp ứng điều kiện tự động sẽ chờ HR đối chiếu. HR xác nhận nội dung và dữ liệu nghỉ trước khi tạo đơn.</p></div></div>
        {verificationDetail && <div className="history-panel"><div className="panel-head"><div><h3>{verificationDetail.subject}</h3><p className="muted">{verificationDetail.from_address} · {formatDate(verificationDetail.received_at)}</p></div><button className="secondary" onClick={() => setVerificationDetail(null)}>Đóng</button></div><pre className="document-preview">{verificationDetail.body_text}</pre><div className="form-grid"><label>Mã nhân viên<input value={verificationLeave.employee_code} onChange={(e) => setVerificationLeave({ ...verificationLeave, employee_code: e.target.value })} placeholder="VD: NV001" /></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – từ ngày" : "Từ ngày"}<input type="date" value={verificationLeave.start_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, start_date: e.target.value })} /></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – đến ngày" : "Đến ngày"}<input type="date" value={verificationLeave.end_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, end_date: e.target.value })} /></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – buổi bắt đầu" : "Buổi bắt đầu"}<select value={verificationLeave.start_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, start_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – buổi kết thúc" : "Buổi kết thúc"}<select value={verificationLeave.end_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, end_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" && <><label>Kỳ nghỉ cũ – từ ngày<input type="date" value={verificationLeave.previous_start_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_start_date: e.target.value })} /></label><label>Kỳ nghỉ cũ – đến ngày<input type="date" value={verificationLeave.previous_end_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_end_date: e.target.value })} /></label><label>Kỳ nghỉ cũ – buổi bắt đầu<select value={verificationLeave.previous_start_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_start_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label><label>Kỳ nghỉ cũ – buổi kết thúc<select value={verificationLeave.previous_end_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_end_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label></>}</div><p className="muted">{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Đối chiếu đúng đơn cũ và ngày mới. Hệ thống kiểm tra đơn duy nhất, số dư và ngày trùng trước khi cập nhật." : "Hãy đối chiếu nội dung email và các ngày trước khi xác nhận."}</p><div className="button-row">{!new Set(["LEAVE_CANCELLATION_REQUIRES_HR", "LEAVE_CHANGE_REQUIRES_HR"]).has(verificationDetail.reason_code) && <button className="primary" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date} onClick={() => { if (window.confirm("Xác nhận tạo đơn nghỉ đã duyệt và cập nhật số dư phép cho nhân viên này?")) void resolveVerification(verificationDetail.id, "resolved", true); }}>Xác minh & tạo đơn nghỉ</button>}{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" && <button className="primary" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date || !verificationLeave.previous_start_date || !verificationLeave.previous_end_date} onClick={() => { if (window.confirm("Xác nhận thay thế đơn nghỉ cũ bằng kỳ nghỉ mới và cập nhật số dư?")) void resolveVerification(verificationDetail.id, "resolved", false, false, true); }}>Xác minh & đổi ngày</button>}{verificationDetail.reason_code === "LEAVE_CANCELLATION_REQUIRES_HR" && <button className="danger-link" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date} onClick={() => { if (window.confirm("Xác nhận hủy đơn nghỉ khớp chính xác và hoàn số dư phép?")) void resolveVerification(verificationDetail.id, "resolved", false, true); }}>Xác minh & hủy đơn nghỉ</button>}<button className="secondary" onClick={() => resolveVerification(verificationDetail.id, "resolved")}>Đã xác minh, không tạo đơn</button><button className="danger-link" onClick={() => { const reason = window.prompt("Lý do đánh dấu email không hợp lệ:"); if (reason?.trim()) void resolveVerification(verificationDetail.id, "rejected", false, false, false, reason.trim()); }}>Không hợp lệ</button></div></div>}
        <div className="table-wrap"><table><thead><tr><th>TIÊU ĐỀ</th><th>NGƯỜI GỬI</th><th>LÝ DO</th><th>NHẬN LÚC</th><th></th></tr></thead><tbody>{verificationItems.map((item) => <tr key={item.id}><td>{item.subject}</td><td>{item.from_address}</td><td>{item.reason_code.replaceAll("_", " ").toLowerCase()}</td><td>{formatDate(item.received_at)}</td><td><button onClick={() => api<VerificationDetail>(`/verification-items/${item.id}`).then((detail) => { setVerificationLeave({ employee_code: "", start_date: "", end_date: "", previous_start_date: "", previous_end_date: "" }); setVerificationDetail(detail); }).catch((cause: unknown) => setError(message(cause)))}>Mở</button></td></tr>)}{!verificationItems.length && <tr><td colSpan={5} className="empty">Không có email chờ xác minh.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "desktop" && <><section className="panel"><div className="panel-head"><div><h2>Điền mẫu DOCX</h2><p className="muted">Thay placeholder trên bản sao mới. Hệ thống không sửa mẫu nguồn và không tự soạn điều khoản hợp đồng.</p></div></div><form className="modal" onSubmit={fillDocxTemplate}><label>Đường dẫn mẫu DOCX trên máy HR<input value={docxTemplatePath} onChange={(e) => setDocxTemplatePath(e.target.value)} placeholder={`${sandboxRoot}/HR_AI/templates/contracts/mau.docx`} required /></label><label>Tên tệp kết quả<input value={docxOutputName} onChange={(e) => setDocxOutputName(e.target.value)} placeholder="HDLD_NV001_2027.docx" required /></label><label>Giá trị placeholder (JSON)<textarea value={docxReplacements} onChange={(e) => setDocxReplacements(e.target.value)} rows={10} required /></label><p className="muted">Dùng khóa như <code>full_name</code> cho placeholder <code>{"{{full_name}}"}</code>. Placeholder chưa được điền sẽ làm thao tác thất bại. Kết quả được lưu trong <code>{`${sandboxRoot}/HR_AI/contracts/`}</code>.</p><div className="button-row"><button className="primary" disabled={!docxTemplatePath || !docxOutputName}>Xác nhận và tạo bản DOCX</button></div></form>{createdDocxPath && <div className="link-code"><strong>Đã tạo</strong><span>{createdDocxPath}</span></div>}</section><section className="panel"><div className="panel-head"><div><h2>Thao tác PDF</h2><p className="muted">Hỗ trợ merge, rotate và extract_pages. Tệp đầu vào phải nằm trong HR_AI/workspace; kết quả không ghi đè tệp cũ.</p></div></div><form className="modal" onSubmit={transformPdf}><label>Thao tác và tệp (JSON)<textarea value={pdfTransformJson} onChange={(e) => setPdfTransformJson(e.target.value)} rows={9} required /></label><p className="muted">Merge nhận nhiều tệp; rotate cần <code>rotation</code> 90/180/270; extract_pages cần mảng <code>pages</code> đánh số từ 1. Hệ thống lưu payload xác nhận đã mã hóa và chỉ thực thi đúng payload đó một lần.</p><div className="button-row"><button className="primary">Chuẩn bị và xác nhận PDF</button></div></form>{pdfTransformPath && <div className="link-code"><strong>Đã tạo</strong><span>{pdfTransformPath}</span></div>}</section></>}
      {tab === "vehicles" && <section className="panel">
        <div className="panel-head"><div><h2>Đăng ký vé xe tháng</h2><p className="muted">Biển số và chủ xe được che và mã hóa trong PostgreSQL, chỉ giải mã cho tài khoản có quyền. Ba Đình - ICT · Indovina 6317889-001.</p></div>{canWriteEmployees && <div className="button-row"><input type="month" value={parkingMonth} onChange={(e) => setParkingMonth(e.target.value)} /><a className="primary" href={`/api/v1/vehicles/export-monthly?month=${encodeURIComponent(parkingMonth)}`} style={{ textDecoration: "none", display: "inline-flex", alignItems: "center", padding: "8px 14px", borderRadius: "8px" }}>Xuất Phiếu gửi xe (.xlsx)</a></div>}</div>
        <div className="inline-form"><input placeholder="Tìm theo tên chủ xe, biển số hoặc hiệu xe..." value={vehicleQuery} onChange={(e) => setVehicleQuery(e.target.value)} /></div>
        {canWriteEmployees && <form className="form-grid" onSubmit={addVehicle}><label>Nhân viên (tùy chọn)<select value={vehicleForm.employee_id} onChange={(e) => setVehicleForm({ ...vehicleForm, employee_id: e.target.value })}><option value="">Chưa gắn hồ sơ</option>{employees.map((emp) => <option key={emp.id} value={emp.id}>{emp.employee_code} — {emp.full_name}</option>)}</select></label><label>Chủ xe (nếu chưa gắn)<input value={vehicleForm.owner_name} onChange={(e) => setVehicleForm({ ...vehicleForm, owner_name: e.target.value })} placeholder="Nguyễn Văn A" /></label><label>Biển kiểm soát<input value={vehicleForm.license_plate} onChange={(e) => setVehicleForm({ ...vehicleForm, license_plate: e.target.value })} placeholder="29A-123.45" required /></label><label>Loại xe<select value={vehicleForm.vehicle_type} onChange={(e) => setVehicleForm({ ...vehicleForm, vehicle_type: e.target.value })}><option value="motorbike">Xe máy (100k)</option><option value="car">Ô tô (1.5M)</option><option value="bicycle">Xe đạp</option><option value="other">Khác</option></select></label><label>Hiệu xe<input value={vehicleForm.brand_model} onChange={(e) => setVehicleForm({ ...vehicleForm, brand_model: e.target.value })} placeholder="Airblade / Vision / Ford" /></label><label>Màu xe<input value={vehicleForm.color} onChange={(e) => setVehicleForm({ ...vehicleForm, color: e.target.value })} placeholder="Đen / Trắng" /></label><button className="primary">Thêm xe</button></form>}
        <div className="table-wrap"><table><thead><tr><th>CHỦ XE</th><th>BIỂN SỐ</th><th>LOẠI XE</th><th>HIỆU XE / MÀU</th><th>VÉ THÁNG</th></tr></thead><tbody>{vehicles.map((v) => <tr key={v.id}><td>{v.employee_name ?? v.employee_code ?? "—"}</td><td><code>{v.license_plate}</code> <small className="muted">({v.license_plate_masked})</small></td><td>{v.vehicle_type === "car" ? "Ô tô" : v.vehicle_type === "motorbike" ? "Xe máy" : v.vehicle_type}</td><td>{[v.brand_model, v.color].filter(Boolean).join(" · ") || "—"}</td><td>{v.monthly_parking_enrolled ? "Có" : "Không"}</td></tr>)}{!vehicles.length && <tr><td colSpan={5} className="empty">Chưa có xe đăng ký.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "assets" && <section className="panel">
        <div className="panel-head"><div><h2>Quản lý tài sản & bàn giao (R35–R37)</h2><p className="muted">Theo dõi danh mục thiết bị, cấp phát và thu hồi kèm lịch sử bàn giao.</p></div></div>
        {canWriteEmployees && <form className="form-grid" onSubmit={addAsset}><label>Mã tài sản<input value={assetForm.asset_code} onChange={(e) => setAssetForm({ ...assetForm, asset_code: e.target.value })} placeholder="LAP-001" required /></label><label>Tên thiết bị<input value={assetForm.name} onChange={(e) => setAssetForm({ ...assetForm, name: e.target.value })} placeholder="MacBook Pro 14 M3" required /></label><label>Loại<select value={assetForm.category} onChange={(e) => setAssetForm({ ...assetForm, category: e.target.value })}><option value="laptop">Laptop</option><option value="monitor">Màn hình</option><option value="phone">Điện thoại</option><option value="accessory">Phụ kiện</option><option value="other">Khác</option></select></label><label>Serial<input value={assetForm.serial_number} onChange={(e) => setAssetForm({ ...assetForm, serial_number: e.target.value })} placeholder="C02..." /></label><button className="primary">Thêm tài sản</button></form>}
        <div className="table-wrap"><table><thead><tr><th>MÃ</th><th>TÊN THIẾT BỊ</th><th>LOẠI / SERIAL</th><th>TRẠNG THÁI</th><th>NGƯỜI GIỮ</th><th>THAO TÁC</th></tr></thead><tbody>{assets.map((a) => <tr key={a.id}><td><code>{a.asset_code}</code></td><td>{a.name}</td><td>{[a.category, a.serial_number].filter(Boolean).join(" · ")}</td><td>{a.status}</td><td>{a.assigned_employee_name ? `${a.assigned_employee_code ?? ""} ${a.assigned_employee_name}` : "Trong kho"}</td><td>{canWriteEmployees && (a.status === "in_stock" ? <div className="button-row"><select value={assetAssignEmployeeId[a.id] ?? ""} onChange={(e) => setAssetAssignEmployeeId({ ...assetAssignEmployeeId, [a.id]: e.target.value })}><option value="">Chọn NV...</option>{employees.map((emp) => <option key={emp.id} value={emp.id}>{emp.employee_code} — {emp.full_name}</option>)}</select><button onClick={() => void assignAsset(a.id)} disabled={!assetAssignEmployeeId[a.id]}>Cấp phát</button></div> : a.status === "assigned" ? <button className="secondary" onClick={() => void returnAsset(a.id)}>Thu hồi</button> : null)}</td></tr>)}{!assets.length && <tr><td colSpan={6} className="empty">Chưa có tài sản nào.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "departments" && <section className="panel"><div className="panel-head"><div><h2>Cơ cấu phòng ban</h2><p className="muted">Danh mục phòng ban dùng trong hồ sơ nhân viên</p></div></div>{canWriteEmployees && <form className="inline-form" onSubmit={addDepartment}><input placeholder="Tên phòng ban mới" value={newDepartment} onChange={(e) => setNewDepartment(e.target.value)} required /><button className="primary">Thêm phòng ban</button></form>}<div className="department-list">{departments.map((d) => <div key={d.id}><span className="department-icon">▦</span><strong>{d.name}</strong><code>{d.id}</code></div>)}{!departments.length && <p className="empty">Chưa có phòng ban.</p>}</div></section>}
    </main>
    {showEmployeeForm && <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setShowEmployeeForm(false); }}>
      <form className="modal" onSubmit={saveEmployee}>
        <div className="modal-head"><div><p className="eyebrow">HỒ SƠ NHÂN SỰ</p><h2>{editingId ? "Cập nhật nhân viên" : "Thêm nhân viên"}</h2></div><button type="button" className="icon-button" onClick={() => setShowEmployeeForm(false)}>×</button></div>
        <div className="form-grid">
          <label>Mã nhân viên<input value={employeeForm.employee_code} disabled={Boolean(editingId)} onChange={(e) => setEmployeeForm({ ...employeeForm, employee_code: e.target.value })} required /></label>
          <label>Họ và tên<input value={employeeForm.full_name} onChange={(e) => setEmployeeForm({ ...employeeForm, full_name: e.target.value })} required /></label>
          <label>Ngày sinh<input type="date" value={employeeForm.dob} onChange={(e) => setEmployeeForm({ ...employeeForm, dob: e.target.value })} /></label>
          <label>Giới tính<input value={employeeForm.gender} onChange={(e) => setEmployeeForm({ ...employeeForm, gender: e.target.value })} /></label>
          <label>Email công việc<input type="email" value={employeeForm.work_email} onChange={(e) => setEmployeeForm({ ...employeeForm, work_email: e.target.value })} /></label>
          <label>Email cá nhân<input type="email" value={employeeForm.personal_email} onChange={(e) => setEmployeeForm({ ...employeeForm, personal_email: e.target.value })} /></label>
          <label>Số điện thoại<input value={employeeForm.phone} onChange={(e) => setEmployeeForm({ ...employeeForm, phone: e.target.value })} /></label>
          <label>CCCD<input value={employeeForm.national_id} onChange={(e) => setEmployeeForm({ ...employeeForm, national_id: e.target.value })} /></label>
          <label>Chức danh<input value={employeeForm.position} onChange={(e) => setEmployeeForm({ ...employeeForm, position: e.target.value })} /></label>
          <label>Phòng ban<select value={employeeForm.department_id} onChange={(e) => setEmployeeForm({ ...employeeForm, department_id: e.target.value })}><option value="">Chưa gán</option>{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
          <label>Quản lý trực tiếp<select value={employeeForm.manager_id} onChange={(e) => setEmployeeForm({ ...employeeForm, manager_id: e.target.value })}><option value="">Chưa gán</option>{employees.filter((item) => item.id !== editingId).map((item) => <option key={item.id} value={item.id}>{item.employee_code} · {item.full_name}</option>)}</select></label>
          <label>Ngày vào làm<input type="date" value={employeeForm.hire_date} onChange={(e) => setEmployeeForm({ ...employeeForm, hire_date: e.target.value })} /></label>
          <label>Trạng thái<select value={employeeForm.status} onChange={(e) => setEmployeeForm({ ...employeeForm, status: e.target.value, termination_date: e.target.value === "terminated" ? employeeForm.termination_date : "" })}><option value="active">Đang làm việc</option><option value="on_leave">Đang nghỉ</option><option value="terminated">Đã nghỉ việc</option></select></label>
          {employeeForm.status === "terminated" && <label>Ngày nghỉ<input type="date" value={employeeForm.termination_date} onChange={(e) => setEmployeeForm({ ...employeeForm, termination_date: e.target.value })} required /></label>}
          <label className="wide-field">Địa chỉ<textarea value={employeeForm.address} onChange={(e) => setEmployeeForm({ ...employeeForm, address: e.target.value })} /></label>
          <label className="wide-field">Ghi chú<textarea value={employeeForm.notes} onChange={(e) => setEmployeeForm({ ...employeeForm, notes: e.target.value })} /></label>
        </div>
        <div className="modal-actions"><button type="button" className="secondary" onClick={() => setShowEmployeeForm(false)}>Hủy</button><button className="primary" disabled={busy}>{busy ? "Đang lưu…" : "Lưu hồ sơ"}</button></div>
      </form>
    </div>}
  </div>;
}

function defaultScope(scopeType: string) { return scopeType.includes("/") ? scopeType.split("/")[0] : scopeType; }
function formatDate(value: string | null) { return value ? new Intl.DateTimeFormat("vi-VN").format(new Date(`${value}T00:00:00`)) : "—"; }
function formatTimestamp(value: string) { return new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(new Date(value)); }
function formatMoney(value: string, currency: string) { return `${new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(Number(value))} ${currency}`; }
function statusLabel(value: string) { return value === "active" ? "Đang làm việc" : value === "on_leave" ? "Đang nghỉ" : "Đã nghỉ việc"; }
function message(error: unknown) { return error instanceof Error ? error.message : "Đã xảy ra lỗi. Vui lòng thử lại."; }
