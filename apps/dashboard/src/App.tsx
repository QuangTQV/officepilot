import { FormEvent, useCallback, useEffect, useState } from "react";
import { AttendancePanel } from "./AttendancePanel";
import { HandoffsPanel } from "./HandoffsPanel";
import { RecurringTasksPanel } from "./RecurringTasksPanel";
import { DocTemplatesPanel } from "./DocTemplatesPanel";
import { ToolCatalogPanel } from "./ToolCatalogPanel";
import { EmailReplyPanel } from "./EmailReplyPanel";
import { OcrSettingsPanel } from "./OcrSettingsPanel";
import { Icon, type IconName } from "./Icons";
import { OverviewPanel, type WorkCounts } from "./OverviewPanel";

type CurrentUser = { id: string; username: string; role: string | null; csrf_token: string; permissions?: Record<string, string> };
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
  discord_user_id: string | null;
  reassigned_from?: string | null;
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
  reassigned_from?: string | null;
  role_id: string | null;
  role_code: string | null;
  is_active: boolean;
};
type EffectivePermission = { permission_code: string; allowed: boolean; reason: string; effective_scope: string | null };
type TelegramLinkCode = { code: string; expires_at: string };
type VerificationRecord = { id: string; source?: "email" | "chat"; reason_code: string; subject: string; from_address: string; received_at: string; created_at: string; days?: number; remaining_days_at_submission?: number | null };
type BatchApproveResult = { approved: number; results: { id: string; status: "approved" | "failed" | "skipped"; detail?: string }[] };
type VerificationProposal = { employee_code: string; start_date: string; end_date: string; start_session: string; end_session: string };
type VerificationDetail = { id: string; source?: "email" | "chat"; status: string; reason_code: string; subject: string; from_address: string; received_at: string; body_text: string; proposed?: VerificationProposal | null };
type VerificationLeaveDraft = { employee_code: string; start_date: string; end_date: string; start_session?: string; end_session?: string; previous_start_date: string; previous_end_date: string; previous_start_session?: string; previous_end_session?: string };
type DocumentRecord = { id: string; title: string; document_no: string | null; version: string | null; status: string; source_name: string; effective_from: string | null; effective_to: string | null; created_at: string };
type StructuredSheet = { sheet: string; role: "table" | "reference" | "ignore"; header_row: number | null; columns: string[]; row_count: number; sample_rows?: string[][] };
type StructuredDatasetRecord = { id: string; title: string; source_name: string; file_kind: string; status: string; sheets: StructuredSheet[]; created_at: string };
type StructuredPreview = { filename: string; sheets: StructuredSheet[] };
type ConfiguredDataTool = { id: string; name: string; tool_name: string; description: string; enabled: boolean; aliases: Record<string, string>; dataset: StructuredDatasetRecord | null };
type DocumentConflictRecord = { id: string; status: string; created_at: string; differences: Record<string, unknown>; document_a: { id: string; title: string; document_no: string | null; version: string | null; status: string; applies_to: string | null }; document_b: { id: string; title: string; document_no: string | null; version: string | null; status: string; applies_to: string | null } };
type ConflictPoint = { topic: string; claim_a: string; claim_b: string; relation: string; severity: string; evidence_a: string; evidence_b: string; citation_a: string; citation_b: string };
type DocumentConflictDetail = { id: string; status: string; differences: Record<string, unknown>; document_a: { id: string; title: string; document_no: string | null; version: string | null; effective_from: string | null; content: string; applies_to: string | null }; document_b: { id: string; title: string; document_no: string | null; version: string | null; effective_from: string | null; content: string; applies_to: string | null } };
type WikiPageSummary = { slug: string; title: string; updated_at: string; source_count: number };
type WikiPageSource = { title: string; document_no: string | null; version: string | null; effective_from: string | null };
type WikiPageDetail = { slug: string; title: string; content_md: string; updated_at: string; sources: WikiPageSource[] };
type WikiPageVersionRecord = { version: number; content_md: string; source_document_ids: string[]; created_at: string };
type WikiHealth = { active_pages: number; stale_pages: number };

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
type ContractDraftInfo = { draft_id: string; confirmation_hash: string; employee: string; contract_no: string; contract_type: string; start_date: string; end_date: string | null; expires_at: string; confirmation_required: boolean; preview_text: string };
type VehicleRecord = { id: string; employee_id: string | null; employee_code: string | null; employee_name: string | null; owner_name_masked: string | null; license_plate: string; license_plate_masked: string; color: string | null; brand_model: string | null; vehicle_type: string; monthly_parking_enrolled: boolean; is_active: boolean; notes: string | null };
type AssetRecord = { id: string; asset_code: string; company_id: string | null; name: string; category: string; serial_number: string | null; status: string; assigned_employee_id: string | null; assigned_employee_code: string | null; assigned_employee_name: string | null; assigned_at: string | null; purchase_date: string | null; notes: string | null };
type LeaveAutoApprovalConfig = { enabled: boolean; max_days: number; source: "database" | "environment" | "default" };
type GmailWatcherConfig = { query: string; mailbox: string; poll_seconds: number; backend: "api" | "browser"; browser_account: string; send_enabled: boolean; source: string };
type LeaveCalendar = { working_days: number[]; holidays: string[]; source: string };
type BrowserPolicy = { domains: string[]; actions: Array<"read" | "fill" | "select" | "click" | "press" | "submit">; source: string };
type BrowserDomainGuide = { domain: string; instructions: string; has_image: boolean; image_sha256: string | null; image_bytes: number | null; created_at: string; updated_at: string };
type ConfigurableTool = { name: string; description: string; permission: string; reference_count: number };
type ToolReference = { id: string; tool_name: string; title: string; source_name: string; sha256: string; created_at: string };
type WorkflowDefinition = { code: string; name: string; purpose: string; instructions: string; examples: string[]; required_inputs: string[]; steps: string[]; business_rules: string[]; expected_output: string; enabled: boolean; version: number };
type WorkflowStep = { name: string; description: string; permission: string };
type WorkflowDraft = Omit<WorkflowDefinition, "version">;
type AdminOverview = {
  toolCount: number;
  referenceCount: number;
  leaveAutomationEnabled: boolean;
  mcpServerCount: number;
  mcpEnabledCount: number;
  componentCount: number;
  unavailableCount: number;
};
type LLMProfile = {
  name: string; provider: "openai_compat" | "anthropic"; model: string; base_url: string;
  data_policy: "local_only" | "allow_cloud"; context_tokens: number; temperature: number;
  max_tokens: number; timeout_s: number; fallback: string[]; api_key_header: string; api_key_prefix: string; api_key_configured: boolean;
  api_key_env: string | null; api_key_source: "database" | "environment" | "missing"; source: "database" | "file";
};
type LLMProfileDraft = Omit<LLMProfile, "name" | "api_key_configured" | "api_key_source" | "source"> & { api_key: string; clear_api_key: boolean };
type EmbeddingProfile = { provider: "sentence_transformers" | "azure_openai"; model: string; endpoint: string | null; deployment: string | null; dimensions: number; batch_size: number; timeout_s: number; data_policy: "local_only" | "allow_cloud"; api_key_env: string | null; api_key_configured: boolean; api_key_source: string; source: string };

const emptyEmployee = {
  employee_code: "", full_name: "", dob: "", gender: "", work_email: "",
  personal_email: "", phone: "", discord_user_id: "", position: "", department_id: "", manager_id: "",
  hire_date: "", termination_date: "", status: "active", national_id: "", address: "", notes: "",
};
const emptyWorkflow: WorkflowDraft = { code: "", name: "", purpose: "", instructions: "", examples: [""], required_inputs: [], steps: [], business_rules: [""], expected_output: "", enabled: false };

export default function App() {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [csrf, setCsrf] = useState("");
  const [error, setErrorState] = useState("");
  const [notice, setNoticeState] = useState("");
  // One message at a time: a new result replaces an older error (a stale error used to hide a later success).
  const setError = useCallback((value: string) => { setErrorState(value); if (value) setNoticeState(""); }, []);
  const setNotice = useCallback((value: string) => { setNoticeState(value); if (value) setErrorState(""); }, []);
  const [tab, setTab] = useState("overview");
  const [permissionQuery, setPermissionQuery] = useState("");
  const [workCounts, setWorkCounts] = useState<WorkCounts>({ verification: null, handoffs: null, attendance: null });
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
  const [detailDiscordInput, setDetailDiscordInput] = useState("");
  const [scopeUserId, setScopeUserId] = useState("");
  const [scopeDepartmentIds, setScopeDepartmentIds] = useState<string[]>([]);
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [structuredFile, setStructuredFile] = useState<File | null>(null);
  const [structuredPreview, setStructuredPreview] = useState<StructuredPreview | null>(null);
  const [structuredTitle, setStructuredTitle] = useState("");
  const [structuredSheets, setStructuredSheets] = useState<StructuredSheet[]>([]);
  const [structuredDatasets, setStructuredDatasets] = useState<StructuredDatasetRecord[]>([]);
  const [documentPreview, setDocumentPreview] = useState<{ title: string; content: string } | null>(null);
  const [documentConflicts, setDocumentConflicts] = useState<DocumentConflictRecord[]>([]);
  const [documentConflictDetail, setDocumentConflictDetail] = useState<DocumentConflictDetail | null>(null);
  const [wikiPages, setWikiPages] = useState<WikiPageSummary[]>([]);
  const [wikiHealth, setWikiHealth] = useState<WikiHealth | null>(null);
  const [wikiSearch, setWikiSearch] = useState("");
  const [selectedWikiPage, setSelectedWikiPage] = useState<WikiPageDetail | null>(null);
  const [selectedWikiVersions, setSelectedWikiVersions] = useState<WikiPageVersionRecord[]>([]);
  const [verificationItems, setVerificationItems] = useState<VerificationRecord[]>([]);
  const [batchSelection, setBatchSelection] = useState<string[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);
  const [verificationDetail, setVerificationDetail] = useState<VerificationDetail | null>(null);
  const [verificationLeave, setVerificationLeave] = useState<VerificationLeaveDraft>({ employee_code: "", start_date: "", end_date: "", start_session: "full", end_session: "full", previous_start_date: "", previous_end_date: "", previous_start_session: "full", previous_end_session: "full" });
  const [docxTemplatePath, setDocxTemplatePath] = useState("");
  const [docxOutputName, setDocxOutputName] = useState("");
  const [docxReplacements, setDocxReplacements] = useState("{\n  \"full_name\": \"\"\n}");
  const [createdDocxPath, setCreatedDocxPath] = useState("");
  const [pdfTransformJson, setPdfTransformJson] = useState('{\n  "operation": "merge",\n  "input_paths": ["D:/HR_AI/workspace/a.pdf", "D:/HR_AI/workspace/b.pdf"],\n  "output_name": "merged.pdf",\n  "pages": [],\n  "rotation": null\n}');
  const [pdfTransformPath, setPdfTransformPath] = useState("");
  const [xlsxEditJson, setXlsxEditJson] = useState('{\n  "source_path": "D:/HR_AI/workspace/nhan_su.xlsx",\n  "output_name": "nhan_su_da_sua.xlsx",\n  "edits": [{ "sheet": "Sheet1", "cell": "B2", "value": "Nguyễn An" }]\n}');
  const [xlsxEditPath, setXlsxEditPath] = useState("");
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
  const [templateForm, setTemplateForm] = useState({ name: "", contract_type: "probation", version: 1 });
  const [templateFile, setTemplateFile] = useState<File | null>(null);
  const [contractDraft, setContractDraft] = useState<ContractDraftInfo | null>(null);
  const [printers, setPrinters] = useState<string[]>([]);
  const [selectedPrinter, setSelectedPrinter] = useState("");
  const [leaveAutoApproval, setLeaveAutoApproval] = useState<LeaveAutoApprovalConfig>({ enabled: false, max_days: 0, source: "default" });
  const [configurableTools, setConfigurableTools] = useState<ConfigurableTool[]>([]);
  const [toolReferences, setToolReferences] = useState<ToolReference[]>([]);
  const [configuredDataTools, setConfiguredDataTools] = useState<ConfiguredDataTool[]>([]);
  const [dataToolDraft, setDataToolDraft] = useState({ name: "", description: "" });
  const [selectedDataToolId, setSelectedDataToolId] = useState("");
  const [dataToolFile, setDataToolFile] = useState<File | null>(null);
  const [dataToolPreview, setDataToolPreview] = useState<StructuredPreview | null>(null);
  const [dataToolSheets, setDataToolSheets] = useState<StructuredSheet[]>([]);
  const [dataToolTableSheet, setDataToolTableSheet] = useState("");
  const [dataToolAliasesJson, setDataToolAliasesJson] = useState("{}");
  const [busyDataTool, setBusyDataTool] = useState(false);
  const [workflows, setWorkflows] = useState<WorkflowDefinition[]>([]);
  const [workflowHistory, setWorkflowHistory] = useState<Record<string, { version: number; definition: WorkflowDefinition }[]>>({});
  const [workflowSteps, setWorkflowSteps] = useState<WorkflowStep[]>([]);
  const [workflowDraft, setWorkflowDraft] = useState<WorkflowDraft>(emptyWorkflow);
  const [workflowEditingCode, setWorkflowEditingCode] = useState<string | null>(null);
  const [savingWorkflows, setSavingWorkflows] = useState(false);
  const [referenceToolName, setReferenceToolName] = useState("");
  const [referenceFile, setReferenceFile] = useState<File | null>(null);
  const [savingLeaveAutoApproval, setSavingLeaveAutoApproval] = useState(false);
  const [uploadingToolReference, setUploadingToolReference] = useState(false);
  const [adminOverview, setAdminOverview] = useState<AdminOverview | null>(null);
  const [backupSchedule, setBackupSchedule] = useState({ weekday: 6, hour: 2, minute: 0 });
  const [backupRetention, setBackupRetention] = useState(8);
  const [maxConcurrentJobs, setMaxConcurrentJobs] = useState(1);
  const [llmProfiles, setLlmProfiles] = useState<LLMProfile[]>([]);
  const [selectedLLMProfile, setSelectedLLMProfile] = useState("agent_main");
  const [llmProfileDraft, setLLMProfileDraft] = useState<LLMProfileDraft | null>(null);
  const [savingLLMProfile, setSavingLLMProfile] = useState(false);
  const [testingLLMProfile, setTestingLLMProfile] = useState(false);
  const [llmTestResult, setLLMTestResult] = useState<{ healthy: boolean; detail?: string; model?: string } | null>(null);
  const [agentPrompt, setAgentPrompt] = useState("");
  const [agentPromptSource, setAgentPromptSource] = useState("built_in");
  const [imagesAllowCloud, setImagesAllowCloud] = useState(false);
  const [gmailConfig, setGmailConfig] = useState<GmailWatcherConfig>({ query: "label:HR-AI is:unread", mailbox: "me", poll_seconds: 120, backend: "api", browser_account: "", send_enabled: false, source: "environment" });
  const [leaveCalendar, setLeaveCalendar] = useState<LeaveCalendar>({ working_days: [0,1,2,3,4], holidays: [], source: "environment" });
  const [embeddingProfile, setEmbeddingProfile] = useState<EmbeddingProfile | null>(null);
  const [embeddingKey, setEmbeddingKey] = useState("");
  const [browserPolicy, setBrowserPolicy] = useState<BrowserPolicy>({ domains: [], actions: ["read"], source: "environment" });
  const [browserDomainsInput, setBrowserDomainsInput] = useState("");
  const [browserGuides, setBrowserGuides] = useState<BrowserDomainGuide[]>([]);
  const [browserGuideDomain, setBrowserGuideDomain] = useState("");
  const [browserGuideInstructions, setBrowserGuideInstructions] = useState("");
  const [browserGuideImage, setBrowserGuideImage] = useState<File | null>(null);
  const [savingBrowserGuide, setSavingBrowserGuide] = useState(false);
  const [desktopEnabled, setDesktopEnabled] = useState(true);

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const headers = new Headers(init.headers);
    if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
    if (["POST", "PUT", "PATCH", "DELETE"].includes((init.method ?? "GET").toUpperCase()) && csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
    const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: "same-origin" });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const detail = data?.detail;
      const code = detail && typeof detail === "object" && !Array.isArray(detail) && typeof detail.code === "string" ? detail.code : undefined;
      const ownerLabel = detail && typeof detail === "object" && !Array.isArray(detail) && typeof detail.owner_label === "string" ? detail.owner_label : undefined;
      throw new ApiError(errorDetail(detail) ?? `Yêu cầu lỗi (${response.status})`, response.status, code, ownerLabel);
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
      setNewRoleId((old) => old || roleData.find((role) => role.code === "hr")?.id || roleData.find((role) => role.code !== "employee")?.id || "");
      setSelectedRole((old) => old || roleData[0]?.id || "");
    }
  }, [api, user?.role]);

  // Interface hint only: the API still authorizes every request.
  const can = useCallback((code: string) => Boolean(user?.permissions?.[code]), [user?.permissions]);

  const refreshWorkCounts = useCallback(() => {
    if (!user) return;
    if (user.permissions?.["leave.verify.resolve"]) api<unknown[]>("/verification-items").then((items) => setWorkCounts((current) => ({ ...current, verification: items.length }))).catch(() => undefined);
    if (user.permissions?.["hr.handoff.manage"]) api<unknown[]>("/hr-handoffs?state=active").then((items) => setWorkCounts((current) => ({ ...current, handoffs: items.length }))).catch(() => undefined);
    if (user.permissions?.["attendance.exception.manage"]) {
      const now = new Date();
      const month = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
      api<{ items: unknown[] }>(`/attendance?month=${month}&state=pending`).then((data) => setWorkCounts((current) => ({ ...current, attendance: data.items.length }))).catch(() => undefined);
    }
  }, [api, user]);

  useEffect(() => {
    refreshWorkCounts();
    const timer = window.setInterval(refreshWorkCounts, 60_000);
    return () => window.clearInterval(timer);
  }, [refreshWorkCounts, tab]);

  useEffect(() => {
    if (!notice || error) return;
    const timer = window.setTimeout(() => setNotice(""), 5000);
    return () => window.clearTimeout(timer);
  }, [notice, error]);

  useEffect(() => { setError(""); setNotice(""); }, [tab]);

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
    const tasks: Promise<void>[] = [];
    if (can("docs.conflict.decide")) tasks.push(Promise.all([
      api<DocumentRecord[]>("/documents?status=pending"),
      api<DocumentConflictRecord[]>("/documents/conflicts/list?status=open"),
    ]).then(([pendingDocuments, conflicts]) => { setDocuments(pendingDocuments); setDocumentConflicts(conflicts); }));
    if (can("structured_data.manage")) tasks.push(api<StructuredDatasetRecord[]>("/structured-data?status_filter=pending").then(setStructuredDatasets));
    Promise.all(tasks).catch((cause: unknown) => setError(message(cause)));
  }, [api, can, tab, user]);

  useEffect(() => {
    if (!user || tab !== "wiki" || !can("docs.read")) return;
    Promise.all([
      api<WikiPageSummary[]>("/wiki/pages"),
      api<WikiHealth>("/wiki/health"),
    ])
      .then(([pages, health]) => { setWikiPages(pages); setWikiHealth(health); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, can, tab, user]);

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
      api<Record<string, { path?: string; source?: string; weekday?: number; hour?: number; minute?: number; value?: number }>>("/settings"),
    ]).then(([componentRows, incidentRows, backupRows, settingsMap]) => {
      setComponents(componentRows); setIncidents(incidentRows); setBackups(backupRows);
      const configured = settingsMap.desktop_agent_root;
      if (settingsMap.backup_schedule) setBackupSchedule({ weekday: settingsMap.backup_schedule.weekday ?? 6, hour: settingsMap.backup_schedule.hour ?? 2, minute: settingsMap.backup_schedule.minute ?? 0 });
      if (settingsMap.backup_retention?.value) setBackupRetention(settingsMap.backup_retention.value);
      if (settingsMap.max_concurrent_jobs?.value) setMaxConcurrentJobs(settingsMap.max_concurrent_jobs.value);
      if (configured?.path) {
        setSandboxRoot(configured.path);
        setSandboxRootInput(configured.path);
        setSandboxRootSource(configured.source === "database" ? "database" : "default");
      }
    }).catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || user.role !== "superadmin" || tab !== "operations") return;
    Promise.all([api<BrowserPolicy>("/desktop/config/browser-policy"), api<{ enabled: boolean }>("/desktop/config/enabled"), api<BrowserDomainGuide[]>("/tool-config/browser-guides")])
      .then(([policy, enabled, guides]) => { setBrowserPolicy(policy); setBrowserDomainsInput(policy.domains.join(", ")); setDesktopEnabled(enabled.enabled); setBrowserGuides(guides); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    // Only roles that may read system settings ask for them; others would get 403 and a denied-access audit row.
    if (!user || tab !== "desktop" || !can("system.monitor")) return;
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
  }, [api, can, tab, user]);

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
    if (!user || user.role !== "superadmin" || tab !== "tool_config") return;
    Promise.all([
      api<LeaveAutoApprovalConfig>("/tool-config/leave-auto-approval"),
      api<GmailWatcherConfig>("/tool-config/gmail"),
      api<LeaveCalendar>("/tool-config/leave-calendar"),
      api<ConfigurableTool[]>("/tool-config/tools"),
      api<ToolReference[]>("/tool-config/references"),
      api<ConfiguredDataTool[]>("/structured-data/tools"),
    ])
      .then(([leaveConfig, gmail, calendar, tools, references, dataTools]) => {
        setLeaveAutoApproval(leaveConfig);
        setGmailConfig(gmail);
        setLeaveCalendar(calendar);
        setConfigurableTools(tools);
        setToolReferences(references);
        setConfiguredDataTools(dataTools);
        setSelectedDataToolId((current) => current || dataTools[0]?.id || "");
        setReferenceToolName((current) => current || tools[0]?.name || "");
      })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || user.role !== "superadmin" || tab !== "workflow_config") return;
    api<{ workflows: WorkflowDefinition[]; history: Record<string, { version: number; definition: WorkflowDefinition }[]>; available_steps: WorkflowStep[] }>("/tool-config/workflows")
      .then((result) => { setWorkflows(result.workflows); setWorkflowHistory(result.history); setWorkflowSteps(result.available_steps); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || user.role !== "superadmin" || tab !== "admin") return;
    Promise.all([
      api<ConfigurableTool[]>("/tool-config/tools"),
      api<LeaveAutoApprovalConfig>("/tool-config/leave-auto-approval"),
      api<MCPServerRecord[]>("/mcp/servers"),
      api<ComponentState[]>("/system/components"),
      api<LLMProfile[]>("/llm-config/profiles"),
    ])
      .then(([tools, leaveConfig, servers, components, profiles]) => {
        setLlmProfiles(profiles);
        setAdminOverview({
        toolCount: tools.length,
        referenceCount: tools.reduce((total, tool) => total + tool.reference_count, 0),
        leaveAutomationEnabled: leaveConfig.enabled,
        mcpServerCount: servers.length,
        mcpEnabledCount: servers.filter((server) => server.enabled).length,
        componentCount: components.length,
        unavailableCount: components.filter((component) => component.status === "unavailable").length,
        });
      })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || user.role !== "superadmin" || tab !== "llm_config") return;
    Promise.all([api<LLMProfile[]>("/llm-config/profiles"), api<{content:string;source:string}>("/llm-config/agent-prompt"), api<EmbeddingProfile>("/llm-config/embedding")])
      .then(([profiles, prompt, embedding]) => { setLlmProfiles(profiles); setSelectedLLMProfile((current) => profiles.some((profile) => profile.name === current) ? current : profiles[0]?.name ?? ""); setAgentPrompt(prompt.content); setAgentPromptSource(prompt.source); setEmbeddingProfile(embedding); })
      .catch((cause: unknown) => setError(message(cause)));
    api<{ images_allow_cloud: boolean }>("/llm-config/vision-policy").then((policy) => setImagesAllowCloud(policy.images_allow_cloud)).catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    const profile = llmProfiles.find((item) => item.name === selectedLLMProfile);
    if (!profile) return;
    setLLMProfileDraft({
      provider: profile.provider, model: profile.model, base_url: profile.base_url,
      data_policy: profile.data_policy, context_tokens: profile.context_tokens,
      temperature: profile.temperature, max_tokens: profile.max_tokens, timeout_s: profile.timeout_s,
      fallback: profile.fallback, api_key: "", clear_api_key: false,
      api_key_env: profile.api_key_env ?? "",
      api_key_header: profile.api_key_header, api_key_prefix: profile.api_key_prefix,
    });
  }, [llmProfiles, selectedLLMProfile]);

  useEffect(() => {
    if (!user || tab !== "contracts") return;
    const templates = can("contract.create") ? api<ContractTemplateRecord[]>("/contract-templates") : Promise.resolve([]);
    Promise.all([templates, api<ContractRecord[]>("/contracts")])
      .then(([templateRows, records]) => { setContractTemplates(templateRows); setContractRows(records); })
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user, can]);

  async function resolveVerification(itemId: string, status: "resolved" | "rejected", createLeaveRequest = false, cancelLeaveRequest = false, replaceLeaveRequest = false, note = "") {
    try {
      await api(`/verification-items/${itemId}`, {
        method: "PATCH",
        body: JSON.stringify({ status, create_leave_request: createLeaveRequest,
          cancel_leave_request: cancelLeaveRequest,
          replace_leave_request: replaceLeaveRequest,
          note,
          // Empty fields (e.g. the previous period, used only for date changes) are left out: the API rejects "" as a date.
          ...(createLeaveRequest || cancelLeaveRequest || replaceLeaveRequest ? Object.fromEntries(Object.entries(verificationLeave).filter(([, value]) => value !== "")) : {}) }),
      });
      setVerificationItems((items) => items.filter((item) => item.id !== itemId));
      setVerificationDetail(null);
      setVerificationLeave({ employee_code: "", start_date: "", end_date: "", start_session: "full", end_session: "full", previous_start_date: "", previous_end_date: "", previous_start_session: "full", previous_end_session: "full" });
      setNotice(createLeaveRequest ? "Đã duyệt và tạo đơn nghỉ, đồng thời cập nhật số dư phép. Nhân viên sẽ nhận thông báo trong vài phút." : cancelLeaveRequest ? "Đã hủy đơn nghỉ khớp email và hoàn số dư phép." : replaceLeaveRequest ? "Đã thay thế đơn nghỉ cũ và cập nhật số dư phép." : status === "resolved" ? "Đã đánh dấu email đã được HR xác minh." : "Đã đánh dấu email không hợp lệ.");
    } catch (cause) {
      setError(message(cause));
    }
  }

  async function openWikiPage(slug: string) {
    setError("");
    try {
      const [detail, versions] = await Promise.all([
        api<WikiPageDetail>(`/wiki/pages/${slug}`),
        api<WikiPageVersionRecord[]>(`/wiki/pages/${slug}/versions`),
      ]);
      setSelectedWikiPage(detail);
      setSelectedWikiVersions(versions);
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

  async function previewStructuredFile() {
    if (!structuredFile) return;
    const body = new FormData(); body.append("file", structuredFile);
    try {
      const preview = await api<StructuredPreview>("/structured-data/preview", { method: "POST", body });
      setStructuredPreview(preview);
      setStructuredTitle(structuredFile.name.replace(/\.[^.]+$/, ""));
      setStructuredSheets(preview.sheets.map((sheet) => ({ ...sheet, role: sheet.header_row ? "table" : "reference" })));
      setNotice("Đã đọc cấu trúc file. Kiểm tra vai trò từng sheet trước khi đưa vào hàng chờ duyệt.");
    } catch (cause) { setError(message(cause)); }
  }

  async function uploadStructuredFile(event: FormEvent) {
    event.preventDefault();
    if (!structuredFile || !structuredPreview) return;
    const body = new FormData();
    body.append("file", structuredFile);
    body.append("title", structuredTitle);
    body.append("sheet_config_json", JSON.stringify(structuredSheets.map(({ sheet, role, header_row }) => ({ sheet, role, header_row }))));
    try {
      await api("/structured-data", { method: "POST", body });
      setStructuredFile(null); setStructuredPreview(null); setStructuredSheets([]);
      setStructuredDatasets(await api<StructuredDatasetRecord[]>("/structured-data?status_filter=pending"));
      setNotice("Đã đưa dữ liệu vào hàng chờ duyệt. Bot chỉ tra cứu sau khi admin kích hoạt.");
    } catch (cause) { setError(message(cause)); }
  }

  async function reviewStructuredDataset(datasetId: string, status: "active" | "disputed") {
    try {
      await api(`/structured-data/${datasetId}/review`, { method: "PUT", body: JSON.stringify({ status }) });
      setStructuredDatasets((rows) => rows.filter((row) => row.id !== datasetId));
      setNotice(status === "active" ? "Đã kích hoạt nguồn dữ liệu có cấu trúc." : "Đã chuyển nguồn dữ liệu sang cần xem.");
    } catch (cause) { setError(message(cause)); }
  }

  async function decideDocumentConflict(
    conflictId: string,
    choice: "apply_a" | "apply_b" | "apply_both" | "reject_b",
    note?: string,
  ) {
    try {
      await api(`/documents/conflicts/${conflictId}/decision`, {
        method: "POST", body: JSON.stringify({ choice, note }),
      });
      setDocumentConflicts((items) => items.filter((item) => item.id !== conflictId));
      setDocumentConflictDetail(null);
      setNotice(choice === "reject_b" ? "Đã từ chối tài liệu mới; tài liệu cũ tiếp tục hiệu lực." : choice === "apply_both" ? "Đã áp dụng hai tài liệu theo phạm vi ghi nhận." : "Đã ghi nhận tài liệu được chọn và lưu quyết định.");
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

  async function editXlsx(event: FormEvent) {
    event.preventDefault();
    setError(""); setXlsxEditPath("");
    let operation: { source_path: string; output_name: string; edits: { sheet: string; cell: string; value: unknown }[] };
    try {
      const value: unknown = JSON.parse(xlsxEditJson);
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Nhập JSON object mô tả thao tác XLSX.");
      operation = value as typeof operation;
      if (!operation.source_path || !operation.output_name || !Array.isArray(operation.edits) || !operation.edits.length) {
        throw new Error("Cần source_path, output_name và ít nhất một edit.");
      }
    } catch (cause) { setError(message(cause)); return; }
    try {
      const prepared = await api<{ confirmation_id: string; confirmation_hash: string; source_path: string; output_name: string; edit_count: number }>("/desktop/office/xlsx/prepare", {
        method: "POST", body: JSON.stringify(operation),
      });
      const confirmed = window.confirm("Tạo bản XLSX mới từ “" + prepared.source_path + "”, áp dụng " + prepared.edit_count + " thay đổi và lưu thành “" + prepared.output_name + "”? File nguồn giữ nguyên. Xác nhận có hiệu lực 10 phút.");
      if (!confirmed) { setNotice("Thao tác XLSX đã chuẩn bị; chưa thực hiện. Xác nhận sẽ hết hạn sau 10 phút."); return; }
      const result = await api<{ path: string }>("/desktop/office/xlsx/confirm", {
        method: "POST", body: JSON.stringify({ confirmation_id: prepared.confirmation_id, confirmation_hash: prepared.confirmation_hash }),
      });
      setXlsxEditPath(result.path);
      setNotice("Đã tạo bản XLSX mới.");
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
      api<CurrentUser>("/auth/me").then((current) => { setUser(current); setCsrf(current.csrf_token); }).catch(() => undefined);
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
    event.preventDefault(); setError("");
    const rawDiscord = employeeForm.discord_user_id.trim();
    if (rawDiscord && !/^\d+$/.test(rawDiscord)) {
      setError("Discord User ID chỉ được chứa chữ số (Snowflake 64-bit).");
      return;
    }
    setBusy(true);
    const body = {
      ...employeeForm,
      work_email: employeeForm.work_email || null,
      personal_email: employeeForm.personal_email || null,
      gender: employeeForm.gender || null,
      phone: employeeForm.phone || null,
      discord_user_id: rawDiscord || null,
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
      const submit = (overwriteDiscord: boolean) =>
        api<EmployeeDetail>(`/employees${editingId ? `/${editingId}` : ""}`, {
          method: editingId ? "PATCH" : "POST",
          body: JSON.stringify({ ...body, overwrite_discord: overwriteDiscord }),
        });
      let saved: EmployeeDetail;
      try {
        saved = await submit(false);
      } catch (cause) {
        if (!confirmDiscordOverwrite(cause, employeeForm.full_name.trim() || employeeForm.employee_code.trim() || "hồ sơ này")) {
          throw cause;
        }
        saved = await submit(true);
      }
      if (detailEmployee && editingId === detailEmployee.id) {
        setDetailEmployee(saved);
        setDetailDiscordInput(saved.discord_user_id ?? "");
        setDiscordLinked(Boolean(saved.discord_user_id));
      } else if (saved.reassigned_from && detailEmployee && detailEmployee.discord_user_id === saved.discord_user_id) {
        setDetailEmployee({ ...detailEmployee, discord_user_id: null });
        setDetailDiscordInput("");
        setDiscordLinked(false);
      }
      const suffix = saved.reassigned_from ? ` (đã gỡ Discord ID khỏi ${saved.reassigned_from})` : "";
      setNotice((editingId ? "Đã cập nhật hồ sơ." : "Đã tạo hồ sơ nhân viên.") + suffix);
      setShowEmployeeForm(false); setEditingId(null); setEmployeeForm(emptyEmployee);
      if (!editingId) setEmployeePage(1);
      await loadEmployees(editingId ? employeePage : 1);
      if (saved.reassigned_from && user?.role === "superadmin") {
        await loadDashboard();
      }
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
        discord_user_id: detail.discord_user_id ?? "",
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
    setError(""); setNotice("");
    const cleanedDiscord = newDiscordId.trim();
    if (cleanedDiscord && !/^\d+$/.test(cleanedDiscord)) {
      setError("Discord User ID chỉ được chứa chữ số (Snowflake 64-bit).");
      return;
    }
    const payload = {
      dashboard_username: newUsername, password: newPassword, role_id: newRoleId,
      employee_id: newEmployeeId || null,
      discord_user_id: cleanedDiscord || null,
    };
    try {
      const submit = (overwriteDiscord: boolean) =>
        api<UserRecord>('/users', {
          method: "POST",
          body: JSON.stringify({ ...payload, overwrite_discord: overwriteDiscord }),
        });
      let created: UserRecord;
      try {
        created = await submit(false);
      } catch (cause) {
        if (!confirmDiscordOverwrite(cause, newUsername.trim() || "tài khoản mới")) {
          throw cause;
        }
        created = await submit(true);
      }
      setNewUsername(""); setNewPassword(""); setNewEmployeeId(""); setNewDiscordId("");
      setNotice(
        created.reassigned_from
          ? `Đã tạo tài khoản (đã gỡ Discord ID khỏi ${created.reassigned_from}).`
          : "Đã tạo tài khoản."
      );
      await Promise.all([loadDashboard(), loadEmployees()]);
    } catch (cause) { setError(message(cause)); }
  }

  async function saveUserDiscord(target: UserRecord) {
    const raw = (discordDrafts[target.id] ?? target.discord_user_id ?? "").trim();
    if (raw && !/^\d+$/.test(raw)) {
      setError("Discord User ID chỉ được chứa chữ số (Snowflake 64-bit).");
      return;
    }
    setError(""); setNotice("");
    try {
      const submit = (overwriteDiscord: boolean) =>
        api<UserRecord>(`/users/${target.id}/discord`, {
          method: "PUT",
          body: JSON.stringify({ discord_user_id: raw || null, overwrite_discord: overwriteDiscord }),
        });
      let updated: UserRecord;
      try {
        updated = await submit(false);
      } catch (cause) {
        if (!confirmDiscordOverwrite(cause, target.dashboard_username ?? "tài khoản này")) {
          throw cause;
        }
        updated = await submit(true);
      }
      if (updated.reassigned_from) {
        if (detailEmployee && updated.discord_user_id && detailEmployee.discord_user_id === updated.discord_user_id && detailEmployee.id !== updated.employee_id) {
          setDetailEmployee({ ...detailEmployee, discord_user_id: null });
          setDetailDiscordInput("");
          setDiscordLinked(false);
        }
        await Promise.all([loadDashboard(), loadEmployees()]);
      } else {
        setUsers((current) => current.map((item) => (item.id === updated.id ? updated : item)));
        setDiscordDrafts((current) => ({ ...current, [updated.id]: updated.discord_user_id ?? "" }));
      }
      setNotice(
        updated.discord_user_id
          ? `Đã gán Discord ID ${updated.discord_user_id} cho ${updated.dashboard_username ?? "tài khoản"}${updated.reassigned_from ? ` (đã gỡ khỏi ${updated.reassigned_from})` : ""}.`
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
      setDetailDiscordInput(detail.discord_user_id ?? "");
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
      setDetailDiscordInput("");
      setDetailEmployee({ ...detailEmployee, discord_user_id: null });
      setEmployees((current) => current.map((item) => (item.id === detailEmployee.id ? { ...item, discord_user_id: null } : item)));
      setNotice("Đã gỡ liên kết Discord.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveEmployeeDiscord() {
    if (!detailEmployee) return;
    const raw = detailDiscordInput.trim();
    if (raw && !/^\d+$/.test(raw)) {
      setError("Discord User ID chỉ được chứa chữ số (Snowflake 64-bit).");
      return;
    }
    setError(""); setNotice("");
    try {
      const submit = (overwriteDiscord: boolean) =>
        api<EmployeeDetail>(`/employees/${detailEmployee.id}/discord`, {
          method: "PUT",
          body: JSON.stringify({ discord_user_id: raw || null, overwrite_discord: overwriteDiscord }),
        });
      let updated: EmployeeDetail;
      try {
        updated = await submit(false);
      } catch (cause) {
        if (!confirmDiscordOverwrite(cause, detailEmployee.full_name)) {
          throw cause;
        }
        updated = await submit(true);
      }
      setDetailEmployee(updated);
      setDetailDiscordInput(updated.discord_user_id ?? "");
      setDiscordLinked(Boolean(updated.discord_user_id));
      await loadEmployees();
      if (updated.reassigned_from && user?.role === "superadmin") {
        await loadDashboard();
      }
      setNotice(
        updated.discord_user_id
          ? `Đã gán Discord ID ${updated.discord_user_id} cho ${updated.full_name}${updated.reassigned_from ? ` (đã gỡ khỏi ${updated.reassigned_from})` : ""}.`
          : `Đã gỡ Discord ID của ${updated.full_name}.`
      );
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

  async function saveOperationsConfig(event: FormEvent) {
    event.preventDefault();
    try {
      await Promise.all([
        api("/settings/backup_schedule", { method: "PUT", body: JSON.stringify({ value: backupSchedule }) }),
        api("/settings/backup_retention", { method: "PUT", body: JSON.stringify({ value: backupRetention }) }),
        api("/settings/max_concurrent_jobs", { method: "PUT", body: JSON.stringify({ value: maxConcurrentJobs }) }),
      ]);
      setNotice("Đã lưu lịch sao lưu, lưu giữ và giới hạn job; cấu hình áp dụng ở worker.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveBrowserPolicy(event: FormEvent) {
    event.preventDefault();
    const domains = browserDomainsInput.split(",").map((value) => value.trim().toLowerCase()).filter(Boolean);
    try {
      const saved = await api<BrowserPolicy>("/desktop/config/browser-policy", {
        method: "PUT", body: JSON.stringify({ domains, actions: browserPolicy.actions }),
      });
      setBrowserPolicy(saved);
      setBrowserDomainsInput(saved.domains.join(", "));
      setNotice("Đã lưu whitelist và hành động trình duyệt trên Desktop Agent.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveBrowserGuide(event: FormEvent) {
    event.preventDefault();
    const domain = browserGuideDomain.trim().toLowerCase().replace(/\.$/, "");
    const existing = browserGuides.find((guide) => guide.domain === domain);
    setSavingBrowserGuide(true);
    try {
      const saved = await api<BrowserDomainGuide>(existing
        ? `/tool-config/browser-guides/${encodeURIComponent(domain)}`
        : "/tool-config/browser-guides", {
          method: existing ? "PUT" : "POST",
          body: JSON.stringify(existing
            ? { instructions: browserGuideInstructions }
            : { domain, instructions: browserGuideInstructions }),
        });
      if (browserGuideImage) {
        const form = new FormData();
        form.append("file", browserGuideImage);
        await api<BrowserDomainGuide>(`/tool-config/browser-guides/${encodeURIComponent(domain)}/image`, { method: "PUT", body: form });
      }
      const guides = await api<BrowserDomainGuide[]>("/tool-config/browser-guides");
      setBrowserGuides(guides);
      setBrowserGuideDomain(""); setBrowserGuideInstructions(""); setBrowserGuideImage(null);
      setNotice(`Đã lưu hướng dẫn cho ${saved.domain}. Ảnh tham khảo chỉ được gửi đến profile LLM local-only.`);
    } catch (cause) { setError(message(cause)); }
    finally { setSavingBrowserGuide(false); }
  }

  function editBrowserGuide(guide: BrowserDomainGuide) {
    setBrowserGuideDomain(guide.domain);
    setBrowserGuideInstructions(guide.instructions);
    setBrowserGuideImage(null);
  }

  async function deleteBrowserGuide(domain: string) {
    if (!window.confirm(`Xóa hướng dẫn và ảnh tham khảo của ${domain}?`)) return;
    try {
      await api(`/tool-config/browser-guides/${encodeURIComponent(domain)}`, { method: "DELETE" });
      setBrowserGuides(await api<BrowserDomainGuide[]>("/tool-config/browser-guides"));
      if (browserGuideDomain === domain) { setBrowserGuideDomain(""); setBrowserGuideInstructions(""); setBrowserGuideImage(null); }
      setNotice(`Đã xóa hướng dẫn cho ${domain}.`);
    } catch (cause) { setError(message(cause)); }
  }

  async function deleteBrowserGuideImage(domain: string) {
    if (!window.confirm(`Xóa ảnh hướng dẫn của ${domain}?`)) return;
    try {
      await api(`/tool-config/browser-guides/${encodeURIComponent(domain)}/image`, { method: "DELETE" });
      setBrowserGuides(await api<BrowserDomainGuide[]>("/tool-config/browser-guides"));
      setNotice(`Đã xóa ảnh hướng dẫn của ${domain}.`);
    } catch (cause) { setError(message(cause)); }
  }

  async function saveDesktopEnabled(event: FormEvent) {
    event.preventDefault();
    if (!desktopEnabled && !window.confirm("Tắt Desktop Agent? Các thao tác file, Office, in và trình duyệt sẽ dừng cho đến khi được bật lại.")) { setDesktopEnabled(true); return; }
    try {
      const result = await api<{ enabled: boolean }>("/desktop/config/enabled", { method: "PUT", body: JSON.stringify({ enabled: desktopEnabled }) });
      setDesktopEnabled(result.enabled);
      setNotice(result.enabled ? "Đã bật Desktop Agent." : "Đã tắt Desktop Agent; cấu hình được lưu trên máy HR và giữ nguyên sau khi khởi động lại.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveLLMProfile(event: FormEvent) {
    event.preventDefault();
    if (!llmProfileDraft) return;
    if (llmProfileDraft.data_policy === "allow_cloud" && !window.confirm(
      "Profile này có thể gửi nội dung tới dịch vụ đám mây. Xác nhận rằng nhà cung cấp được phép xử lý loại dữ liệu gắn với profile này?",
    )) return;
    setSavingLLMProfile(true);
    try {
      await api(`/llm-config/profiles/${selectedLLMProfile}`, {
        method: "PUT", body: JSON.stringify({
          ...llmProfileDraft,
          fallback: llmProfileDraft.fallback.filter(Boolean),
          api_key: llmProfileDraft.api_key || null,
          api_key_env: llmProfileDraft.api_key_env || null,
        }),
      });
      const profiles = await api<LLMProfile[]>("/llm-config/profiles");
      setLlmProfiles(profiles);
      setLLMTestResult(null);
      setNotice(`Đã lưu profile ${selectedLLMProfile}. Cấu hình áp dụng cho yêu cầu mới.`);
    } catch (cause) { setError(message(cause)); }
    finally { setSavingLLMProfile(false); }
  }

  async function testLLMProfile() {
    setTestingLLMProfile(true);
    setLLMTestResult(null);
    try {
      const result = await api<{ healthy: boolean; detail?: string; model?: string }>(`/llm-config/profiles/${selectedLLMProfile}/test`, { method: "POST" });
      setLLMTestResult(result);
    } catch (cause) { setError(message(cause)); }
    finally { setTestingLLMProfile(false); }
  }

  async function saveVisionPolicy(allow: boolean) {
    if (allow && !window.confirm("Cho phép gửi ảnh tới model API? Ảnh và nội dung cuộc trò chuyện đi kèm (có thể có dữ liệu nhân sự) sẽ được gửi tới nhà cung cấp của profile vision.")) return;
    try {
      const saved = await api<{ images_allow_cloud: boolean }>("/llm-config/vision-policy", { method: "PUT", body: JSON.stringify({ images_allow_cloud: allow }) });
      setImagesAllowCloud(saved.images_allow_cloud);
      setNotice(saved.images_allow_cloud ? "Đã cho phép gửi ảnh tới model API." : "Ảnh chỉ được xử lý bằng model local.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveAgentPrompt(event: FormEvent) {
    event.preventDefault();
    if (!window.confirm("Lưu system prompt mới? Prompt áp dụng cho các job mới; hãy giữ nguyên các quy tắc an toàn và phân quyền.")) return;
    try {
      await api("/llm-config/agent-prompt", { method: "PUT", body: JSON.stringify({ content: agentPrompt }) });
      setAgentPromptSource("database");
      setNotice("Đã lưu system prompt cho các job mới.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveEmbeddingProfile(event: FormEvent) {
    event.preventDefault();
    if (!embeddingProfile) return;
    if (embeddingProfile.data_policy === "allow_cloud" && !window.confirm("Embedding sẽ gửi văn bản tới nhà cung cấp đám mây. Xác nhận chính sách dữ liệu?")) return;
    try {
      await api("/llm-config/embedding", { method: "PUT", body: JSON.stringify({ ...embeddingProfile, api_key: embeddingKey || null }) });
      setEmbeddingKey("");
      setEmbeddingProfile(await api<EmbeddingProfile>("/llm-config/embedding"));
      setNotice("Đã lưu cấu hình embedding; tác vụ mới sẽ dùng cấu hình này.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveLeaveAutoApproval(event: FormEvent) {
    event.preventDefault();
    if (leaveAutoApproval.enabled && !window.confirm(
      `Bật tự động ghi nhận yêu cầu nghỉ phép đủ điều kiện, tối đa ${leaveAutoApproval.max_days} ngày? Yêu cầu mơ hồ hoặc không đạt mọi kiểm tra vẫn chuyển HR xác minh.`,
    )) return;
    setSavingLeaveAutoApproval(true);
    try {
      const saved = await api<LeaveAutoApprovalConfig>("/tool-config/leave-auto-approval", {
        method: "PUT",
        body: JSON.stringify({ enabled: leaveAutoApproval.enabled, max_days: leaveAutoApproval.max_days }),
      });
      setLeaveAutoApproval(saved);
      setNotice(saved.enabled ? "Đã bật tự động duyệt nghỉ phép theo các điều kiện bảo vệ." : "Đã tắt tự động duyệt nghỉ phép.");
    } catch (cause) {
      setError(message(cause));
    } finally {
      setSavingLeaveAutoApproval(false);
    }
  }

  function editWorkflow(workflow?: WorkflowDefinition) {
    if (!workflow) {
      setWorkflowEditingCode(null);
      setWorkflowDraft({ ...emptyWorkflow, examples: [""], business_rules: [""] });
      return;
    }
    setWorkflowEditingCode(workflow.code);
    const { version: _version, ...draft } = workflow;
    setWorkflowDraft(draft);
  }

  async function saveWorkflow(event: FormEvent) {
    event.preventDefault();
    setSavingWorkflows(true);
    try {
      const workflow = {
        ...workflowDraft,
        code: workflowDraft.code.trim(),
        examples: workflowDraft.examples.map((item) => item.trim()).filter(Boolean),
        required_inputs: workflowDraft.required_inputs.map((item) => item.trim()).filter(Boolean),
        business_rules: workflowDraft.business_rules.map((item) => item.trim()).filter(Boolean),
      };
      const next = workflows.filter((item) => item.code !== workflowEditingCode && item.code !== workflow.code);
      const saved = await api<{ workflows: WorkflowDefinition[]; history: Record<string, { version: number; definition: WorkflowDefinition }[]> }>("/tool-config/workflows", {
        method: "PUT", body: JSON.stringify({ workflows: [...next, workflow] }),
      });
      setWorkflows(saved.workflows);
      setWorkflowHistory(saved.history);
      editWorkflow();
      setNotice("Đã lưu workflow. Agent sẽ dùng cấu hình ở các lượt chat mới.");
    } catch (cause) { setError(message(cause)); }
    finally { setSavingWorkflows(false); }
  }

  async function toggleWorkflow(workflow: WorkflowDefinition) {
    try {
      const next = workflows.map((item) => item.code === workflow.code ? { ...item, enabled: !item.enabled } : item);
      const saved = await api<{ workflows: WorkflowDefinition[]; history: Record<string, { version: number; definition: WorkflowDefinition }[]> }>("/tool-config/workflows", {
        method: "PUT", body: JSON.stringify({ workflows: next }),
      });
      setWorkflows(saved.workflows);
      setWorkflowHistory(saved.history);
      setNotice(`Đã ${workflow.enabled ? "tắt" : "bật"} workflow ${workflow.name}.`);
    } catch (cause) { setError(message(cause)); }
  }

  async function saveGmailConfig(event: FormEvent) {
    event.preventDefault();
    try {
      setGmailConfig(await api<GmailWatcherConfig>("/tool-config/gmail", { method: "PUT", body: JSON.stringify({ query: gmailConfig.query, mailbox: gmailConfig.mailbox, poll_seconds: gmailConfig.poll_seconds, backend: gmailConfig.backend, browser_account: gmailConfig.browser_account.trim(), send_enabled: gmailConfig.send_enabled }) }));
      setNotice("Đã lưu cấu hình Gmail; watcher sẽ dùng cấu hình mới ở lần poll tiếp theo.");
    } catch (cause) { setError(message(cause)); }
  }

  async function saveLeaveCalendar(event: FormEvent) {
    event.preventDefault();
    try {
      const holidays = leaveCalendar.holidays.map((value) => value.trim()).filter(Boolean);
      setLeaveCalendar(await api<LeaveCalendar>("/tool-config/leave-calendar", { method: "PUT", body: JSON.stringify({ working_days: leaveCalendar.working_days, holidays }) }));
      setNotice("Đã lưu ngày làm việc và ngày lễ; các luồng nghỉ phép dùng cấu hình mới.");
    } catch (cause) { setError(message(cause)); }
  }

  async function createConfiguredDataTool(event: FormEvent) {
    event.preventDefault();
    setBusyDataTool(true);
    try {
      const created = await api<ConfiguredDataTool>("/structured-data/tools", {
        method: "POST", body: JSON.stringify(dataToolDraft),
      });
      setDataToolDraft({ name: "", description: "" });
      const rows = await api<ConfiguredDataTool[]>("/structured-data/tools");
      setConfiguredDataTools(rows); setSelectedDataToolId(created.id);
      setNotice(`Đã tạo ${created.tool_name}. Gắn một nguồn dữ liệu riêng để hoàn tất cấu hình.`);
    } catch (cause) { setError(message(cause)); }
    finally { setBusyDataTool(false); }
  }

  async function previewConfiguredToolData() {
    if (!dataToolFile || !selectedDataToolId) return;
    setBusyDataTool(true);
    try {
      const form = new FormData(); form.append("file", dataToolFile);
      const preview = await api<StructuredPreview>("/structured-data/preview", { method: "POST", body: form });
      const sheets = preview.sheets.map((sheet) => ({ ...sheet, role: (sheet.header_row ? "table" : "reference") as StructuredSheet["role"] }));
      setDataToolPreview(preview); setDataToolSheets(sheets);
      const table = sheets.find((sheet) => sheet.role === "table");
      setDataToolTableSheet(table?.sheet ?? "");
      if (table) await requestConfiguredToolMapping(table.sheet);
      else setDataToolAliasesJson("{}");
      setNotice("LLM đã đề xuất alias từ mô tả tool và tên cột. Hãy kiểm tra, sửa hoặc nhập mapping trước khi lưu.");
    } catch (cause) { setError(message(cause)); }
    finally { setBusyDataTool(false); }
  }

  async function requestConfiguredToolMapping(sheet: string) {
    if (!dataToolFile || !selectedDataToolId) return;
    const mapForm = new FormData(); mapForm.append("file", dataToolFile); mapForm.append("sheet", sheet);
    const suggestion = await api<{ suggestions: { alias: string; source_column: string }[] }>(
      `/structured-data/tools/${selectedDataToolId}/mapping-suggestion`, { method: "POST", body: mapForm },
    );
    setDataToolAliasesJson(JSON.stringify(Object.fromEntries(suggestion.suggestions.map((item) => [item.alias, item.source_column])), null, 2));
  }

  async function attachConfiguredToolData(event: FormEvent) {
    event.preventDefault();
    const tool = configuredDataTools.find((item) => item.id === selectedDataToolId);
    if (!tool || !dataToolFile || !dataToolPreview || !window.confirm(`Gắn file ${dataToolFile.name} riêng cho ${tool.tool_name}?`)) return;
    let aliases: Record<string, string>;
    try { aliases = JSON.parse(dataToolAliasesJson) as Record<string, string>; }
    catch { setError("Mapping cần là JSON dạng { alias: tên_cột_gốc }."); return; }
    setBusyDataTool(true);
    try {
      const form = new FormData(); form.append("file", dataToolFile);
      form.append("tool_id", selectedDataToolId); form.append("title", dataToolFile.name);
      form.append("alias_mapping_json", JSON.stringify(aliases));
      form.append("sheet_config_json", JSON.stringify(dataToolSheets.map((sheet) => ({
        sheet: sheet.sheet,
        role: sheet.sheet === dataToolTableSheet ? "table" : sheet.role === "table" ? "reference" : sheet.role,
        header_row: sheet.header_row,
      }))));
      await api<{ id: string; status: string }>("/structured-data", { method: "POST", body: form });
      await api(`/structured-data/tools/${selectedDataToolId}/enabled`, { method: "PUT", body: JSON.stringify({ enabled: true }) });
      const rows = await api<ConfiguredDataTool[]>("/structured-data/tools");
      setConfiguredDataTools(rows); setDataToolFile(null); setDataToolPreview(null); setDataToolSheets([]);
      setNotice(`Đã kích hoạt ${tool.tool_name}; nguồn chỉ được truy cập qua tool này.`);
    } catch (cause) { setError(message(cause)); }
    finally { setBusyDataTool(false); }
  }

  async function toggleConfiguredDataTool(tool: ConfiguredDataTool) {
    try {
      await api(`/structured-data/tools/${tool.id}/enabled`, { method: "PUT", body: JSON.stringify({ enabled: !tool.enabled }) });
      setConfiguredDataTools(await api<ConfiguredDataTool[]>("/structured-data/tools"));
    } catch (cause) { setError(message(cause)); }
  }

  async function uploadToolReference(event: FormEvent) {
    event.preventDefault();
    if (!referenceFile || !referenceToolName) return;
    if (!window.confirm(`Gắn “${referenceFile.name}” làm tài liệu tham chiếu cho tool ${referenceToolName}?`)) return;
    setUploadingToolReference(true);
    try {
      const form = new FormData();
      form.append("tool_name", referenceToolName);
      form.append("file", referenceFile);
      await api<ToolReference>("/tool-config/references", { method: "POST", body: form });
      const [tools, references] = await Promise.all([
        api<ConfigurableTool[]>("/tool-config/tools"),
        api<ToolReference[]>("/tool-config/references"),
      ]);
      setConfigurableTools(tools);
      setToolReferences(references);
      setReferenceFile(null);
      setNotice(`Đã gắn tài liệu tham chiếu cho ${referenceToolName}.`);
    } catch (cause) {
      setError(message(cause));
    } finally {
      setUploadingToolReference(false);
    }
  }

  async function deleteToolReference(reference: ToolReference) {
    if (!window.confirm(`Xóa tài liệu “${reference.title}” khỏi tool ${reference.tool_name}?`)) return;
    try {
      await api(`/tool-config/references/${reference.id}`, { method: "DELETE" });
      const [tools, references] = await Promise.all([
        api<ConfigurableTool[]>("/tool-config/tools"),
        api<ToolReference[]>("/tool-config/references"),
      ]);
      setConfigurableTools(tools);
      setToolReferences(references);
      setNotice("Đã xóa tài liệu tham chiếu.");
    } catch (cause) { setError(message(cause)); }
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
    if (!templateFile) {
      setError("Chọn tệp DOCX mẫu để tải lên.");
      return;
    }
    if (!window.confirm("Tải lên và đăng ký mẫu “" + templateFile.name + "”? Desktop Agent sẽ kiểm tra định dạng và lấy danh sách placeholder.")) return;
    try {
      const form = new FormData();
      form.set("name", templateForm.name);
      form.set("contract_type", templateForm.contract_type);
      form.set("version", String(templateForm.version));
      form.set("confirmed", "true");
      form.set("file", templateFile);
      await api("/contract-templates/upload", { method: "POST", body: form });
      setContractTemplates(await api<ContractTemplateRecord[]>("/contract-templates"));
      setTemplateFile(null);
      setNotice("Đã tải lên, kiểm định và đăng ký mẫu DOCX.");
    } catch (cause) { setError(message(cause)); }
  }

  async function setTemplateActive(template: ContractTemplateRecord) {
    const action = template.is_active ? "ngừng sử dụng" : "kích hoạt";
    if (!window.confirm("Xác nhận " + action + " mẫu “" + template.name + "” phiên bản " + template.version + "?")) return;
    try {
      await api("/contract-templates/" + template.id + "/active", {
        method: "PATCH",
        body: JSON.stringify({ is_active: !template.is_active }),
      });
      setContractTemplates(await api<ContractTemplateRecord[]>("/contract-templates"));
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

  useEffect(() => {
    // On phones the navigation is a horizontally scrolling bar: keep the open tab visible.
    document.querySelector(".sidebar .nav.active")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [tab, user]);

  if (!user) return <main className="login-screen"><form className="login-card" onSubmit={login}>
    <div className="brand-mark">HR</div><p className="eyebrow">LOCAL HR SYSTEM</p><h1>Đăng nhập</h1>
    <p className="muted">Bảng điều khiển nhân sự nội bộ</p>
    <label>Tên đăng nhập<input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required /></label>
    <label>Mật khẩu<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
    {error && <p className="error">{error}</p>}
    <button className="primary full" disabled={busy}>{busy ? "Đang đăng nhập…" : "Đăng nhập"}</button>
  </form></main>;

  // Buttons follow the same permission the API checks, not the role name.
  const canWriteEmployees = can("hr.employee.write");
  type NavItem = { tab: string; label: string; icon: IconName; show: boolean; active?: boolean; badge?: number | null };
  const navGroups: { label: string; items: NavItem[] }[] = [
    { label: "", items: ([{ tab: "overview", label: "Tổng quan", icon: "home", show: true }] as NavItem[]) },
    { label: "CÔNG VIỆC", items: ([
      { tab: "verification", label: "Duyệt nghỉ phép", icon: "inbox" as IconName, show: can("leave.verify.resolve"), badge: workCounts.verification },
      { tab: "handoffs", label: "Yêu cầu chuyển HR", icon: "handoff" as IconName, show: can("hr.handoff.manage"), badge: workCounts.handoffs },
      { tab: "recurring", label: "Việc định kỳ", icon: "check" as IconName, show: can("tasks.recurring.manage") },
      { tab: "attendance", label: "Đi muộn, vắng mặt", icon: "calendar" as IconName, show: can("attendance.exception.read"), badge: workCounts.attendance },
      { tab: "documents", label: "Tài liệu & dữ liệu", icon: "document" as IconName, show: can("docs.conflict.decide") || can("docs.upload") || can("structured_data.manage") },
      { tab: "wiki", label: "Wiki HR", icon: "document" as IconName, show: can("docs.read") },
      { tab: "contracts", label: "Hợp đồng", icon: "contract" as IconName, show: can("hr.contract.read") || can("contract.create") },
      { tab: "doc_templates", label: "Mẫu giấy tờ", icon: "document" as IconName, show: can("documents.template.manage") },
    ] as NavItem[]) },
    { label: "NHÂN SỰ", items: ([
      { tab: "employees", label: "Nhân viên", icon: "users" as IconName, show: true },
      { tab: "departments", label: "Phòng ban", icon: "building" as IconName, show: true },
      { tab: "vehicles", label: "Xe & Vé tháng", icon: "folder" as IconName, show: true },
      { tab: "assets", label: "Tài sản", icon: "folder" as IconName, show: true },
      { tab: "imports", label: "Import hồ sơ", icon: "upload" as IconName, show: can("sheets.import") },
      { tab: "desktop", label: "Tài liệu máy HR", icon: "folder" as IconName, show: ["superadmin", "hr", "ceo"].includes(user.role ?? "") },
    ] as NavItem[]) },
    { label: "HỆ THỐNG", items: ([
      { tab: "access", label: "Vai trò & quyền", icon: "shield" as IconName, show: can("rbac.manage") },
      { tab: "admin", label: "Trung tâm quản trị", icon: "settings" as IconName, show: user.role === "superadmin", active: ["admin", "tool_config", "tool_catalog", "llm_config", "workflow_config", "mcp", "operations"].includes(tab) },
    ] as NavItem[]) },
  ].map((group) => ({ ...group, items: group.items.filter((item) => item.show).map((item) => ({ ...item, active: item.active ?? tab === item.tab })) }));
  const currentGroup = navGroups.find((group) => group.items.some((item) => item.active))?.label || "TỔNG QUAN";
  const employeePageCount = Math.max(1, Math.ceil(employeeTotal / 20));

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">HR</div><div><strong>OfficePilot</strong><small>HR AI Agent</small></div></div>
      {navGroups.map((group) => group.items.length ? <div className="nav-group" key={group.label}>
        <p className="nav-label">{group.label}</p>
        {group.items.map((item) => <button key={item.tab} title={item.label} className={item.active ? "nav active" : "nav"} onClick={() => setTab(item.tab)}><span className="nav-icon"><Icon name={item.icon} /></span><span className="nav-text">{item.label}</span>{item.badge ? <span className="nav-badge" aria-label={`${item.badge} việc đang chờ`}>{item.badge > 99 ? "99+" : item.badge}</span> : null}</button>)}
      </div> : null)}
      <div className="sidebar-foot"><span className="avatar">{user.username.slice(0, 1).toUpperCase()}</span><div className="user-meta"><strong>{user.username}</strong><small>{ROLE_LABELS[user.role ?? ""] ?? user.role ?? "Quản trị"}</small></div><button className="icon-button" title="Đăng xuất" aria-label="Đăng xuất" onClick={logout}><Icon name="logout" size={17} /></button></div>
    </aside>
    <main className="main">
      <header className="topbar"><div><p className="eyebrow">{currentGroup}</p><h1>{tab === "overview" ? "Tổng quan" : tab === "admin" ? "Trung tâm quản trị" : tab === "employees" ? "Hồ sơ nhân viên" : tab === "access" ? "Vai trò & quyền" : tab === "documents" ? "Duyệt tài liệu" : tab === "wiki" ? "Wiki chính sách HR" : tab === "verification" ? "Xác minh nghỉ phép" : tab === "handoffs" ? "Yêu cầu chuyển HR" : tab === "attendance" ? "Đi muộn, về sớm, vắng mặt" : tab === "recurring" ? "Việc định kỳ" : tab === "doc_templates" ? "Mẫu giấy tờ" : tab === "desktop" ? "Tài liệu máy HR" : tab === "imports" ? "Import hồ sơ" : tab === "operations" ? "Vận hành hệ thống" : tab === "llm_config" ? "AI & nhà cung cấp" : tab === "tool_catalog" ? "Danh mục tool" : tab === "tool_config" ? "Tự động hóa & tài liệu tool" : tab === "workflow_config" ? "Quy trình nghiệp vụ" : tab === "mcp" ? "Tích hợp MCP" : tab === "contracts" ? "Hợp đồng" : tab === "vehicles" ? "Xe & Vé gửi tháng" : tab === "assets" ? "Quản lý tài sản" : "Phòng ban"}</h1></div><div className="topbar-right"><span className="local-pill"><i /> Chạy cục bộ</span><span className="today">{new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium" }).format(new Date())}</span></div></header>
      {(error || notice) && <div role={error ? "alert" : "status"} className={error ? "flash error" : "flash success"}><span className="flash-icon">{error ? "!" : <Icon name="check" size={14} />}</span><span className="flash-text">{error || notice}</span><button aria-label="Đóng thông báo" onClick={() => { setError(""); setNotice(""); }}>×</button></div>}
      {tab === "overview" && <OverviewPanel api={api} username={user.username} can={can} counts={workCounts} onOpen={setTab} />}
      {tab === "admin" && <>
        <section className="admin-welcome"><div><p className="eyebrow">SUPERADMIN</p><h2>Quản lý cấu hình và kết nối</h2><p className="muted">Các khu vực được nhóm theo mục đích; trang này tóm tắt trạng thái để admin biết nơi cần cấu hình hoặc xử lý tiếp.</p></div></section>
        <section className="admin-grid">
          <button className="admin-card" onClick={() => setTab("access")}><span className="admin-card-icon"><Icon name="shield" size={20} /></span><strong>Tài khoản & quyền</strong><p>Tạo tài khoản Dashboard, gán vai trò, phạm vi và ma trận quyền.</p><span className="admin-card-link">Mở quản lý quyền →</span></button>
          <button className="admin-card" onClick={() => setTab("llm_config")}><span className="admin-card-icon"><Icon name="sparkle" size={20} /></span><strong>AI & nhà cung cấp</strong><p>Chọn provider và model theo từng profile, chỉnh endpoint, giới hạn và chính sách dữ liệu.</p><small>{llmProfiles.length ? `${llmProfiles.length} profile chat · ${llmProfiles.filter((profile) => profile.data_policy === "local_only").length} profile local-only` : "Đang tải trạng thái profile…"}</small><span className="admin-card-link">Cấu hình provider & profile →</span></button>
          <button className="admin-card" onClick={() => setTab("tool_catalog")}><span className="admin-card-icon"><Icon name="check" size={20} /></span><strong>Danh mục tool</strong><p>Xem mọi tool của trợ lý: việc tool làm, tham số, quyền cần có, vai trò được dùng, mức rủi ro, có cần xác nhận và số lần gọi.</p><small>Chỉ xem; đổi quyền dùng tool trong Vai trò & quyền</small><span className="admin-card-link">Mở danh mục tool →</span></button>
          <button className="admin-card" onClick={() => setTab("tool_config")}><span className="admin-card-icon"><Icon name="settings" size={20} /></span><strong>Tự động hóa & tri thức tool</strong><p>Cấu hình tự duyệt nghỉ phép theo điều kiện; gắn tài liệu tham chiếu cho từng tool.</p><small>{adminOverview ? `${adminOverview.toolCount} tool · ${adminOverview.referenceCount} tài liệu · Tự duyệt nghỉ ${adminOverview.leaveAutomationEnabled ? "đang bật" : "đang tắt"}` : "Đang tải trạng thái cấu hình…"}</small><span className="admin-card-link">Mở tự động hóa & tài liệu →</span></button>
          <button className="admin-card" onClick={() => setTab("workflow_config")}><span className="admin-card-icon"><Icon name="flow" size={20} /></span><strong>Quy trình nghiệp vụ</strong><p>Ghép yêu cầu thường gặp với các tool tra cứu có sẵn, dữ liệu bắt buộc và quy tắc HR đã duyệt.</p><small>{workflows.filter((item) => item.enabled).length} workflow đang bật</small><span className="admin-card-link">Cấu hình quy trình →</span></button>
          <button className="admin-card" onClick={() => setTab("mcp")}><span className="admin-card-icon"><Icon name="plug" size={20} /></span><strong>Tích hợp MCP</strong><p>Khai báo server, khám phá tool và duyệt riêng từng tool trước khi bật.</p><small>{adminOverview ? `${adminOverview.mcpEnabledCount}/${adminOverview.mcpServerCount} server đang bật` : "Đang tải trạng thái kết nối…"}</small><span className="admin-card-link">Mở cấu hình MCP →</span></button>
          <button className="admin-card" onClick={() => setTab("operations")}><span className="admin-card-icon"><Icon name="pulse" size={20} /></span><strong>Vận hành, máy HR & sao lưu</strong><p>Theo dõi dịch vụ, sửa thư mục sandbox, xem sự cố và lịch sử sao lưu.</p><small>{adminOverview ? `${adminOverview.componentCount} thành phần · ${adminOverview.unavailableCount} không khả dụng` : "Đang tải tình trạng dịch vụ…"}</small><span className="admin-card-link">Mở vận hành hệ thống →</span></button>
          <button className="admin-card" onClick={() => setTab("desktop")}><span className="admin-card-icon"><Icon name="folder" size={20} /></span><strong>Tài liệu & công cụ máy HR</strong><p>Thực hiện thao tác Office/PDF trên máy HR trong giới hạn thư mục sandbox.</p><span className="admin-card-link">Mở công cụ máy HR →</span></button>
          <button className="admin-card" onClick={() => setTab("contracts")}><span className="admin-card-icon"><Icon name="printer" size={20} /></span><strong>Mẫu hợp đồng & in</strong><p>Quản lý mẫu DOCX, tạo bản nháp có xác nhận và theo dõi hợp đồng.</p><span className="admin-card-link">Mở quản lý hợp đồng →</span></button>
        </section>
        <p className="admin-footnote">API key, OAuth token và khóa mã hóa không hiển thị tại đây. Bí mật tiếp tục được quản lý ngoài Dashboard.</p>
      </>}
      {tab === "workflow_config" && user.role === "superadmin" && <>
        <section className="panel">
          <div className="panel-head"><div><h2>{workflowEditingCode ? "Sửa workflow" : "Tạo workflow"}</h2><p className="muted">Chỉ ghép tool tra cứu có sẵn. Agent vẫn kiểm tra quyền người gửi và hỏi lại khi thiếu thông tin.</p></div></div>
          <form className="form-grid" onSubmit={saveWorkflow}>
            <label>Mã workflow<input value={workflowDraft.code} readOnly={!!workflowEditingCode} onChange={(event) => setWorkflowDraft({ ...workflowDraft, code: event.target.value })} placeholder="leave_balance_lookup" required pattern="[a-z][a-z0-9_]{1,59}" /></label>
            <label>Tên hiển thị<input value={workflowDraft.name} onChange={(event) => setWorkflowDraft({ ...workflowDraft, name: event.target.value })} maxLength={120} required /></label>
            <label className="wide-field">Mục đích<input value={workflowDraft.purpose} onChange={(event) => setWorkflowDraft({ ...workflowDraft, purpose: event.target.value })} maxLength={1000} required placeholder="Tra cứu số dư phép của nhân viên theo năm" /></label>
            <label className="wide-field">Mô tả workflow bằng text<textarea value={workflowDraft.instructions} onChange={(event) => setWorkflowDraft({ ...workflowDraft, instructions: event.target.value })} rows={5} maxLength={5000} required placeholder="Ví dụ: Khi nhân viên xin nghỉ, kiểm tra thông tin đơn và lưu vào các hệ thống được kết nối. Nếu thiếu ngày nghỉ thì hỏi lại." /><small>Agent chỉ được dùng tool/quyền hiện có. Bước chưa có connector sẽ được báo chưa hỗ trợ; không nhập mật khẩu, token hay chỉ dẫn chạy lệnh.</small></label>
            <label className="wide-field">Câu người dùng có thể hỏi<textarea value={workflowDraft.examples.join("\n")} onChange={(event) => setWorkflowDraft({ ...workflowDraft, examples: event.target.value.split("\n") })} rows={3} placeholder="Mỗi dòng một câu ví dụ" required /></label>
            <label className="wide-field">Thông tin cần có<textarea value={workflowDraft.required_inputs.join("\n")} onChange={(event) => setWorkflowDraft({ ...workflowDraft, required_inputs: event.target.value.split("\n") })} rows={2} placeholder="Ví dụ: employee_code, year — mỗi dòng một khóa snake_case" /></label>
            <fieldset className="wide-field"><legend>Các bước tra cứu theo thứ tự</legend><div className="step-options">{workflowSteps.map((step) => <label key={step.name}><input type="checkbox" checked={workflowDraft.steps.includes(step.name)} onChange={(event) => setWorkflowDraft({ ...workflowDraft, steps: event.target.checked ? [...workflowDraft.steps, step.name] : workflowDraft.steps.filter((name) => name !== step.name) })} /> {step.name}<small>{step.description} · Quyền: {step.permission || "chưa cấu hình"}</small></label>)}</div></fieldset>
            <label className="wide-field">Quy tắc nghiệp vụ HR đã duyệt<textarea value={workflowDraft.business_rules.join("\n")} onChange={(event) => setWorkflowDraft({ ...workflowDraft, business_rules: event.target.value.split("\n") })} rows={3} placeholder="Mỗi dòng một quy tắc. Không nhập công thức chưa được HR duyệt." /></label>
            <label className="wide-field">Kết quả mong đợi<input value={workflowDraft.expected_output} onChange={(event) => setWorkflowDraft({ ...workflowDraft, expected_output: event.target.value })} maxLength={1000} required placeholder="Ví dụ: số dư năm, số đã dùng, số còn lại" /></label>
            <label className="wide-field"><input type="checkbox" style={{ width: "auto" }} checked={workflowDraft.enabled} onChange={(event) => setWorkflowDraft({ ...workflowDraft, enabled: event.target.checked })} /> Bật workflow cho các lượt chat mới</label>
            <div className="button-row wide-field"><button className="primary" disabled={savingWorkflows || workflowDraft.steps.length === 0}>{savingWorkflows ? "Đang lưu…" : "Lưu workflow"}</button><button type="button" className="secondary" onClick={() => editWorkflow()}>Làm mới</button></div>
          </form>
        </section>
        <section className="panel"><div className="panel-head"><div><h2>Workflow đã cấu hình</h2><p className="muted">Mỗi lần sửa tạo version mới và được ghi audit. Chỉ workflow bật mới được đưa vào hướng dẫn agent.</p></div></div>
          <div className="table-wrap"><table><thead><tr><th>TÊN</th><th>MÃ</th><th>TOOL THEO THỨ TỰ</th><th>VERSION</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{workflows.map((workflow) => <tr key={workflow.code}><td>{workflow.name}<small>{workflow.purpose}</small></td><td><code>{workflow.code}</code></td><td>{workflow.steps.join(" → ")}</td><td>v{workflow.version}<small>{(workflowHistory[workflow.code] ?? []).map((entry) => `v${entry.version}`).join(", ") || "Chưa có bản cũ"}</small></td><td>{workflow.enabled ? "Đang bật" : "Đang tắt"}</td><td><div className="button-row"><button className="secondary" onClick={() => editWorkflow(workflow)}>Sửa</button><button className="secondary" onClick={() => void toggleWorkflow(workflow)}>{workflow.enabled ? "Tắt" : "Bật"}</button></div></td></tr>)}{!workflows.length && <tr><td colSpan={6} className="empty">Chưa có workflow.</td></tr>}</tbody></table></div>
        </section>
      </>}
      {tab === "employees" && <section>
        <div className="stats-row"><article className="stat-card"><span>Tổng nhân viên</span><strong>{employeeTotal}</strong><small>Hồ sơ trong hệ thống</small></article><article className="stat-card"><span>Đang làm việc</span><strong>{employees.filter((e) => e.status === "active").length}</strong><small>Trong trang hiện tại</small></article><article className="stat-card"><span>Phòng ban</span><strong>{departments.length}</strong><small>Đơn vị đã thiết lập</small></article></div>
        <div className="panel"><div className="panel-head"><div><h2>Danh sách nhân viên</h2><p className="muted">{canWriteEmployees ? "Tìm kiếm và cập nhật hồ sơ nhân sự" : "Chỉ xem: tài khoản này chưa được cấp quyền tạo/sửa hồ sơ (hr.employee.write)."}</p></div>{canWriteEmployees && <button className="primary" onClick={() => { setEditingId(null); setEmployeeForm(emptyEmployee); setShowEmployeeForm(true); }}>＋ Thêm nhân viên</button>}</div>
          <div className="filters"><input placeholder="Tìm theo tên, mã NV, Discord ID…" value={search} onChange={(e) => { setSearch(e.target.value); setEmployeePage(1); }} /><select aria-label="Lọc phòng ban" value={departmentFilter} onChange={(e) => { setDepartmentFilter(e.target.value); setEmployeePage(1); }}><option value="">Tất cả phòng ban</option>{departments.map((department) => <option key={department.id} value={department.id}>{department.name}</option>)}</select><select aria-label="Lọc trạng thái" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setEmployeePage(1); }}><option value="">Mọi trạng thái</option><option value="active">Đang làm việc</option><option value="on_leave">Đang nghỉ</option><option value="terminated">Đã nghỉ việc</option></select><span>{employeeTotal} kết quả</span></div>
          {detailEmployee && <div className="history-panel"><div className="panel-head"><div><h2>{detailEmployee.full_name}</h2><p className="muted">{detailEmployee.employee_code} · Chi tiết hồ sơ</p></div><button className="secondary" onClick={() => setDetailEmployee(null)}>Đóng</button></div><div className="detail-tabs">{[["info", "Thông tin"], ["contracts", "Hợp đồng"], ["leave", "Phép"], ["salary", "Lương"], ["telegram", "Kênh chat"], ["history", "Lịch sử"]].map(([key, label]) => <button key={key} className={detailTab === key ? "active" : ""} onClick={() => selectEmployeeDetailTab(key)}>{label}</button>)}</div>{detailTab === "info" && <div className="detail-fields">{[["Mã nhân viên", detailEmployee.employee_code], ["Họ và tên", detailEmployee.full_name], ["Ngày sinh", formatDate(detailEmployee.dob)], ["Giới tính", detailEmployee.gender], ["Email công việc", detailEmployee.work_email], ["Email cá nhân", detailEmployee.personal_email], ["Điện thoại", detailEmployee.phone], ["Discord ID", detailEmployee.discord_user_id], ["Phòng ban", departments.find((item) => item.id === detailEmployee.department_id)?.name], ["Chức danh", detailEmployee.position], ["Ngày vào làm", formatDate(detailEmployee.hire_date)], ["Ngày nghỉ", formatDate(detailEmployee.termination_date)], ["CCCD", detailEmployee.national_id], ["Địa chỉ", detailEmployee.address], ["Ghi chú", detailEmployee.notes]].map(([label, value]) => <div key={label}><small>{label}</small><strong>{value || "—"}</strong></div>)}</div>}{detailTab === "contracts" && <div className="table-wrap"><table><thead><tr><th>SỐ HỢP ĐỒNG</th><th>LOẠI</th><th>THỜI HẠN</th><th>CHỨC DANH</th><th>TRẠNG THÁI</th><th>TỆP</th></tr></thead><tbody>{employeeContracts.map((item) => <tr key={item.id}><td>{item.contract_no}</td><td>{item.contract_type}</td><td>{formatDate(item.start_date)} – {formatDate(item.end_date)}</td><td>{item.position ?? "—"}</td><td>{item.status}</td><td>{item.has_file ? "Có" : "Không"}</td></tr>)}{!employeeContracts.length && <tr><td colSpan={6} className="empty">Chưa có dữ liệu hợp đồng.</td></tr>}</tbody></table></div>}{detailTab === "leave" && <><div className="table-wrap"><table><thead><tr><th>NĂM</th><th>ĐƯỢC HƯỞNG</th><th>ĐÃ DÙNG</th><th>CÒN LẠI</th></tr></thead><tbody>{leaveBalances.map((item) => <tr key={item.year}><td>{item.year}</td><td>{item.entitled_days}</td><td>{item.used_days}</td><td>{item.remaining_days}</td></tr>)}{!leaveBalances.length && <tr><td colSpan={4} className="empty">Chưa có dữ liệu phép.</td></tr>}</tbody></table></div><div className="table-wrap"><table><thead><tr><th>KỲ NGHỈ</th><th>SỐ NGÀY</th><th>TRẠNG THÁI</th><th>THÔNG BÁO</th></tr></thead><tbody>{employeeLeaveRequests.map((item) => <tr key={item.id}><td>{formatDate(item.start_date)} – {formatDate(item.end_date)} ({item.start_session}/{item.end_session})</td><td>{item.days}</td><td>{item.status}</td><td>{item.notification_status}</td></tr>)}{!employeeLeaveRequests.length && <tr><td colSpan={4} className="empty">Chưa có đơn nghỉ.</td></tr>}</tbody></table></div></>}{detailTab === "salary" && <div className="table-wrap"><table><thead><tr><th>HIỆU LỰC TỪ</th><th>LƯƠNG CƠ BẢN</th><th>PHỤ CẤP</th><th>TIỀN TỆ</th></tr></thead><tbody>{compensations.map((item) => <tr key={item.id}><td>{formatDate(item.effective_from)}</td><td>{formatMoney(item.base_salary, item.currency)}</td><td>{Object.entries(item.allowances).map(([name, amount]) => `${name}: ${formatMoney(amount, item.currency)}`).join(" · ") || "—"}</td><td>{item.currency}</td></tr>)}{!compensations.length && <tr><td colSpan={4} className="empty">Chưa có dữ liệu lương hoặc bạn chưa được cấp quyền.</td></tr>}</tbody></table></div>}{detailTab === "telegram" && <div className="detail-status"><h3>Telegram</h3><p>{telegramLinked === null ? "Đang tải…" : telegramLinked ? "Đã liên kết Telegram" : "Chưa liên kết Telegram"}</p>{(canWriteEmployees || can("rbac.manage")) && <div className="button-row"><button className="primary" onClick={createTelegramLinkCode}>Tạo mã Telegram</button>{telegramLinked && <button className="secondary" onClick={unlinkTelegram}>Gỡ liên kết</button>}</div>}{telegramLinkCode && <div className="link-code"><strong>{telegramLinkCode.code}</strong><span>Hết hạn: {formatTimestamp(telegramLinkCode.expires_at)}</span><p>Nhân viên gửi mã này trong chat riêng bằng lệnh <code>/link {telegramLinkCode.code}</code>.</p></div>}<h3 className="channel-heading">Discord</h3><p>{discordLinked === null ? "Đang tải…" : discordLinked ? `Đã liên kết Discord${detailEmployee.discord_user_id ? ` (${detailEmployee.discord_user_id})` : ""}` : "Chưa liên kết Discord"}</p>{canWriteEmployees && <div className="discord-cell" style={{ margin: "10px 0" }}><input aria-label="Discord User ID nhân viên" placeholder="Nhập Discord User ID (VD: 828793696396902421)" inputMode="numeric" value={detailDiscordInput} onChange={(e) => setDetailDiscordInput(e.target.value)} /><button className="primary" type="button" onClick={saveEmployeeDiscord}>Lưu Discord ID</button></div>}{(canWriteEmployees || can("rbac.manage")) && <div className="button-row"><button className="secondary" onClick={createDiscordLinkCode}>Tạo mã Discord</button>{discordLinked && <button className="secondary" onClick={unlinkDiscord}>Gỡ liên kết</button>}</div>}{discordLinkCode && <div className="link-code"><strong>{discordLinkCode.code}</strong><span>Hết hạn: {formatTimestamp(discordLinkCode.expires_at)}</span><p>Nhân viên gửi mã này trong Discord Direct Message bằng <code>/link {discordLinkCode.code}</code>.</p></div>}</div>}{detailTab === "history" && <div className="table-wrap"><table><thead><tr><th>THỜI ĐIỂM</th><th>TRƯỜNG</th><th>GIÁ TRỊ CŨ</th><th>GIÁ TRỊ MỚI</th><th>NGƯỜI SỬA</th></tr></thead><tbody>{employeeHistory.map((item, index) => <tr key={`${item.changed_at}-${item.field_name}-${index}`}><td>{formatTimestamp(item.changed_at)}</td><td>{item.field_name}</td><td>{item.old_value ?? "—"}</td><td>{item.new_value ?? "—"}</td><td>{item.changed_by_username ?? item.changed_by}</td></tr>)}{!employeeHistory.length && <tr><td colSpan={5} className="empty">Chưa có thay đổi được ghi nhận.</td></tr>}</tbody></table></div>}</div>}
          <div className="table-wrap"><table><thead><tr><th>NHÂN VIÊN</th><th>PHÒNG BAN</th><th>CHỨC DANH</th><th>DISCORD ID</th><th>NGÀY VÀO LÀM</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>
            {employees.map((employee) => <tr key={employee.id}><td><div className="employee-cell"><span className="avatar pale">{employee.full_name.slice(0, 1).toUpperCase()}</span><div><strong>{employee.full_name}</strong><small>{employee.employee_code} · {employee.work_email ?? "Chưa có email"}</small></div></div></td><td>{departments.find((d) => d.id === employee.department_id)?.name ?? "—"}</td><td>{employee.position ?? "—"}</td><td>{employee.discord_user_id ? <code>{employee.discord_user_id}</code> : "—"}</td><td>{formatDate(employee.hire_date)}</td><td><span className={`status ${employee.status}`}>{statusLabel(employee.status)}</span></td><td className="actions"><button onClick={() => openEmployeeDetails(employee)}>Chi tiết</button>{canWriteEmployees && <><button onClick={() => editEmployee(employee)}>Sửa</button>{employee.status !== "terminated" && <button className="danger-link" onClick={() => terminateEmployee(employee)}>Nghỉ việc</button>}</>}</td></tr>)}
            {!employees.length && <tr><td colSpan={7} className="empty">Chưa có hồ sơ phù hợp.</td></tr>}
          </tbody></table></div>
          <div className="pagination"><span>Trang {employeePage} / {employeePageCount}</span><div><button className="secondary" disabled={employeePage <= 1} onClick={() => setEmployeePage((page) => Math.max(1, page - 1))}>Trước</button><button className="secondary" disabled={employeePage >= employeePageCount} onClick={() => setEmployeePage((page) => Math.min(employeePageCount, page + 1))}>Tiếp</button></div></div>
        </div>
      </section>}
      {tab === "access" && can("rbac.manage") && <section className="access-grid">
        <div className="panel"><div className="panel-head"><div><h2>Tài khoản</h2><p className="muted">Chỉ tạo tài khoản web cho quản trị viên, HR và quản lý. Nhân viên thường gán Discord ID trực tiếp trong mục Nhân viên.</p></div></div>
          <form className="user-create" onSubmit={addUser}><input placeholder="Tên đăng nhập" value={newUsername} onChange={(e) => setNewUsername(e.target.value)} minLength={3} required /><input type="password" placeholder="Mật khẩu (tối thiểu 12 ký tự)" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} minLength={12} required /><select value={newRoleId} onChange={(e) => setNewRoleId(e.target.value)}>{roles.filter((r) => r.code !== "employee").map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select><select value={newEmployeeId} onChange={(e) => setNewEmployeeId(e.target.value)}><option value="">Tài khoản kỹ thuật</option>{employees.map((e) => <option key={e.id} value={e.id}>{e.employee_code} · {e.full_name}</option>)}</select><input placeholder="Discord User ID (tuỳ chọn)" inputMode="numeric" pattern="[0-9]*" value={newDiscordId} onChange={(e) => setNewDiscordId(e.target.value)} /><button className="primary">Tạo tài khoản</button></form>
          <div className="table-wrap"><table><thead><tr><th>TÀI KHOẢN</th><th>VAI TRÒ</th><th>DISCORD ID</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{users.map((item) => <tr key={item.id}><td><strong>{item.dashboard_username ?? "Telegram user"}</strong></td><td><select value={item.role_id ?? ""} onChange={(e) => changeUserRole(item, e.target.value)}>{roles.filter((r) => r.code !== "employee").map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></td><td><div className="discord-cell"><input aria-label={`Discord ID cho ${item.dashboard_username ?? item.id}`} placeholder="Chưa gán" inputMode="numeric" value={discordDrafts[item.id] ?? item.discord_user_id ?? ""} onChange={(e) => setDiscordDrafts((current) => ({ ...current, [item.id]: e.target.value }))} /><button className="secondary" type="button" onClick={() => saveUserDiscord(item)}>Lưu</button></div></td><td><span className={`status ${item.is_active ? "active" : "terminated"}`}>{item.is_active ? "Hoạt động" : "Đã khóa"}</span></td><td><button className="danger-link" onClick={() => changeUserActive(item)}>{item.is_active ? "Khóa" : "Mở khóa"}</button></td></tr>)}</tbody></table></div>
        </div>
        <div className="panel"><div className="panel-head"><div><h2>Ma trận quyền</h2><p className="muted">Vai trò được cấu hình độc lập</p></div><div className="button-row"><button className="secondary" onClick={restoreRoleDefaults}>Mặc định</button><button className="primary" onClick={saveRolePermissions}>Lưu quyền</button></div></div>
          <select className="role-select" value={selectedRole} onChange={(e) => setSelectedRole(e.target.value)}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select>
          <label className="permission-search"><Icon name="search" size={16} /><input placeholder="Tìm quyền theo tên hoặc mã…" value={permissionQuery} onChange={(e) => setPermissionQuery(e.target.value)} /></label>
          <p className="muted permission-summary">{grants.length}/{permissions.length} quyền đang được cấp cho vai trò này.</p>
          <div className="permission-list">{PERMISSION_GROUPS.map((group) => {
            const query = permissionQuery.trim().toLowerCase();
            const items = permissions.filter((permission) => permissionGroup(permission.code) === group.key && (!query || permission.code.toLowerCase().includes(query) || permission.description.toLowerCase().includes(query)));
            if (!items.length) return null;
            const granted = items.filter((permission) => grants.some((item) => item.permission_code === permission.code)).length;
            return <div className="permission-group" key={group.key}><div className="permission-group-head"><strong>{group.label}</strong><small>{granted}/{items.length} đã cấp</small></div>{items.map((permission) => {
              const grant = grants.find((item) => item.permission_code === permission.code);
              const scopes = permission.scope_type.includes("/") ? permission.scope_type.split("/") : [permission.scope_type];
              return <div className="permission-row" key={permission.code}><label className="permission-check"><input type="checkbox" checked={Boolean(grant)} onChange={(e) => toggleGrant(permission, e.target.checked)} /><span><strong>{permission.description}</strong><small><code>{permission.code}</code></small></span></label><span className={`risk ${permission.risk_level}`}>{RISK_LABELS[permission.risk_level] ?? permission.risk_level}</span>{grant && scopes.length > 1 && <select aria-label="Phạm vi" value={grant.scope} onChange={(e) => setGrantScope(permission.code, e.target.value)}>{scopes.map((scope) => <option key={scope} value={scope}>{SCOPE_LABELS[scope] ?? scope}</option>)}</select>}</div>;
            })}</div>;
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
        {can("structured_data.manage") && <>
        <div className="panel-head"><div><h2>Nạp nguồn dữ liệu có cấu trúc</h2><p className="muted">XLSX/CSV được giữ nguyên làm nguồn dữ liệu. Xem trước từng sheet, chọn bảng dữ liệu, tài liệu tham chiếu hoặc bỏ qua; không nhúng ô bảng vào RAG và không tự suy diễn công thức nghiệp vụ.</p></div></div>
        <form className="form-grid" onSubmit={structuredPreview ? uploadStructuredFile : (event) => { event.preventDefault(); void previewStructuredFile(); }}>
          <label className="wide-field">File XLSX hoặc CSV<input type="file" accept=".xlsx,.csv" onChange={(event) => { setStructuredFile(event.target.files?.[0] ?? null); setStructuredPreview(null); }} required /></label>
          {!structuredPreview ? <button className="primary" type="submit" disabled={!structuredFile}>Xem cấu trúc file</button> : <>
            <label>Tên nguồn<input value={structuredTitle} onChange={(event) => setStructuredTitle(event.target.value)} required /></label>
            {structuredSheets.map((sheet, index) => <div className="history-panel wide-field" key={sheet.sheet}>
              <div className="panel-head"><div><h3>{sheet.sheet}</h3><p className="muted">Dòng tiêu đề gợi ý: {sheet.header_row ?? "chưa chắc chắn"} · {sheet.row_count} dòng · cột: {sheet.columns.join(" | ") || "chưa nhận diện"}</p></div>
                <label>Vai trò<select value={sheet.role} onChange={(event) => setStructuredSheets((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, role: event.target.value as StructuredSheet["role"] } : item))}><option value="table">Bảng dữ liệu</option><option value="reference">Tham chiếu / định nghĩa</option><option value="ignore">Bỏ qua</option></select></label>
              </div>
              {sheet.role === "table" && <label>Dòng tiêu đề<input type="number" min={1} max={50} value={sheet.header_row ?? ""} onChange={(event) => setStructuredSheets((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, header_row: event.target.value ? Number(event.target.value) : null } : item))} /></label>}
            </div>)}
            <p className="muted wide-field">Sheet tham chiếu được đưa kèm kết quả để giải nghĩa mã/ký hiệu. Chỉ admin/HR có quyền mới truy vấn được nguồn đã kích hoạt; kết quả phép lọc và tổng hợp được tính bằng mã xác định.</p>
            <div className="button-row"><button className="primary" type="submit">Lưu chờ duyệt</button><button className="secondary" type="button" onClick={() => { setStructuredPreview(null); setStructuredSheets([]); }}>Hủy xem trước</button></div>
          </>}
        </form>
        <h2>Nguồn dữ liệu chờ duyệt</h2><div className="table-wrap"><table><thead><tr><th>TÊN NGUỒN</th><th>FILE</th><th>SHEET</th><th>THAO TÁC</th></tr></thead><tbody>{structuredDatasets.map((dataset) => <tr key={dataset.id}><td>{dataset.title}</td><td>{dataset.source_name}</td><td>{dataset.sheets.map((sheet) => `${sheet.sheet} (${sheet.role})`).join(", ")}</td><td className="actions"><button onClick={() => reviewStructuredDataset(dataset.id, "active")}>Kích hoạt</button><button className="danger-link" onClick={() => reviewStructuredDataset(dataset.id, "disputed")}>Cần xem</button></td></tr>)}{!structuredDatasets.length && <tr><td colSpan={4} className="empty">Không có nguồn chờ duyệt.</td></tr>}</tbody></table></div>
        </>}
        {can("docs.conflict.decide") && <>
        <div className="panel-head">
          <div><h2>Tài liệu chờ duyệt</h2><p className="muted">Chỉ tài liệu đã duyệt mới xuất hiện trong tra cứu HR.</p></div>
          <button className="secondary" onClick={() => Promise.all([api<DocumentRecord[]>("/documents?status=pending"), api<DocumentConflictRecord[]>("/documents/conflicts/list?status=open")]).then(([pendingDocuments, conflicts]) => { setDocuments(pendingDocuments); setDocumentConflicts(conflicts); }).catch((cause: unknown) => setError(message(cause)))}>Làm mới</button>
        </div>
        {documentPreview && <div className="history-panel"><div className="panel-head"><h3>{documentPreview.title}</h3><button className="secondary" onClick={() => setDocumentPreview(null)}>Đóng</button></div><pre className="document-preview">{documentPreview.content}</pre></div>}
        <h2>Xung đột phiên bản tài liệu</h2><p className="muted">Tự động phát hiện cùng số hiệu hoặc tiêu đề chính xác. Hệ thống không tự chọn tài liệu hiệu lực; người có quyền phải xem nội dung và quyết định.</p>
        {documentConflictDetail && <div className="history-panel"><div className="panel-head"><h3>So sánh nội dung tài liệu</h3><button className="secondary" onClick={() => setDocumentConflictDetail(null)}>Đóng</button></div><p className="muted">Các điểm dưới đây là phát hiện có bằng chứng của AI để HR đối chiếu; AI không chọn tài liệu có hiệu lực.</p>{Array.isArray(documentConflictDetail.differences.differences) && (documentConflictDetail.differences.differences as ConflictPoint[]).map((point, index) => <article className="history-panel" key={`${point.topic}-${index}`}><h4>{point.topic} · {point.severity} · {point.relation}</h4><div className="conflict-columns"><div><strong>A: {point.claim_a}</strong><p>“{point.evidence_a}”</p><small>{point.citation_a}</small></div><div><strong>B: {point.claim_b}</strong><p>“{point.evidence_b}”</p><small>{point.citation_b}</small></div></div></article>)}{documentConflictDetail.differences.comparison_pending === true && <p className="muted">Phân tích tự động chưa hoàn tất. Hãy so sánh nguyên văn hai tài liệu bên dưới.</p>}<div className="conflict-columns"><article><h4>{documentConflictDetail.document_a.title} · {documentConflictDetail.document_a.version ?? "chưa có phiên bản"}</h4><p className="muted">Hiệu lực từ {formatDate(documentConflictDetail.document_a.effective_from)} · Phạm vi: {documentConflictDetail.document_a.applies_to ?? "Chưa giới hạn riêng"}</p><pre className="document-preview">{documentConflictDetail.document_a.content}</pre></article><article><h4>{documentConflictDetail.document_b.title} · {documentConflictDetail.document_b.version ?? "chưa có phiên bản"}</h4><p className="muted">Hiệu lực từ {formatDate(documentConflictDetail.document_b.effective_from)} · Phạm vi: {documentConflictDetail.document_b.applies_to ?? "Chưa giới hạn riêng"}</p><pre className="document-preview">{documentConflictDetail.document_b.content}</pre></article></div><div className="button-row"><button className="primary" onClick={() => { if (window.confirm("Xác nhận áp dụng tài liệu A và đưa tài liệu B thành superseded?")) void decideDocumentConflict(documentConflictDetail.id, "apply_a"); }}>Áp dụng tài liệu A</button><button className="primary" onClick={() => { if (window.confirm("Xác nhận áp dụng tài liệu B và đưa tài liệu A thành superseded?")) void decideDocumentConflict(documentConflictDetail.id, "apply_b"); }}>Áp dụng tài liệu B</button><button className="secondary" onClick={() => { const scope = window.prompt("Ghi rõ phạm vi áp dụng cho hai tài liệu:"); if (scope?.trim() && window.confirm(`Xác nhận áp dụng cả hai theo phạm vi: ${scope.trim()}?`)) void decideDocumentConflict(documentConflictDetail.id, "apply_both", scope.trim()); }}>Áp dụng cả hai theo phạm vi</button><button className="danger-link" onClick={() => { if (window.confirm("Xác nhận từ chối tài liệu B mới?")) void decideDocumentConflict(documentConflictDetail.id, "reject_b"); }}>Từ chối tài liệu B</button></div></div>}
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
        </>}
      </section>}
      {tab === "wiki" && can("docs.read") && <section>
        <div className="stats-row">
          <article className="stat-card"><span>Trang Wiki hiệu lực</span><strong>{wikiHealth?.active_pages ?? wikiPages.length}</strong><small>Đang kích hoạt tìm kiếm RAG & Wiki</small></article>
          <article className="stat-card"><span>Trang cần rà soát nguồn</span><strong>{wikiHealth?.stale_pages ?? 0}</strong><small>Kiểm tra liên kết tài liệu gốc</small></article>
        </div>
        <div className="panel">
          <div className="panel-head">
            <div><h2>Kho Wiki chính sách & Sổ tay nhân viên</h2><p className="muted">Nội dung đã lọc PII và gắn nguồn hiệu lực để AI Agent tra cứu khi nhân viên hỏi trên Discord.</p></div>
            <button className="secondary" onClick={() => Promise.all([api<WikiPageSummary[]>("/wiki/pages"), api<WikiHealth>("/wiki/health")]).then(([pages, health]) => { setWikiPages(pages); setWikiHealth(health); }).catch((cause: unknown) => setError(message(cause)))}>Làm mới</button>
          </div>
          <div className="filters">
            <input placeholder="Lọc trang Wiki theo tiêu đề hoặc slug…" value={wikiSearch} onChange={(e) => setWikiSearch(e.target.value)} />
            <span>{wikiPages.filter((page) => !wikiSearch.trim() || page.title.toLowerCase().includes(wikiSearch.trim().toLowerCase()) || page.slug.toLowerCase().includes(wikiSearch.trim().toLowerCase())).length} trang</span>
          </div>
          {selectedWikiPage && <div className="history-panel">
            <div className="panel-head">
              <div><h3>{selectedWikiPage.title}</h3><p className="muted"><code>{selectedWikiPage.slug}</code> · Cập nhật {formatTimestamp(selectedWikiPage.updated_at)}</p></div>
              <button className="secondary" onClick={() => { setSelectedWikiPage(null); setSelectedWikiVersions([]); }}>Đóng</button>
            </div>
            <p className="muted"><strong>Tài liệu nguồn hiệu lực:</strong> {selectedWikiPage.sources.map((src) => [src.title, src.document_no, src.version ? `v${src.version}` : null, src.effective_from ? `hiệu lực ${formatDate(src.effective_from)}` : null].filter(Boolean).join(" · ")).join(" | ") || "—"}</p>
            <pre className="document-preview">{selectedWikiPage.content_md}</pre>
            {selectedWikiVersions.length > 0 && <p className="muted">Lịch sử phiên bản: {selectedWikiVersions.map((ver) => `v${ver.version} (${formatTimestamp(ver.created_at)})`).join(", ")}</p>}
          </div>}
          <div className="table-wrap"><table><thead><tr><th>TIÊU ĐỀ</th><th>SLUG</th><th>NGUỒN HIỆU LỰC</th><th>CẬP NHẬT</th><th></th></tr></thead><tbody>
            {wikiPages
              .filter((page) => !wikiSearch.trim() || page.title.toLowerCase().includes(wikiSearch.trim().toLowerCase()) || page.slug.toLowerCase().includes(wikiSearch.trim().toLowerCase()))
              .map((page) => <tr key={page.slug}>
                <td><strong>{page.title}</strong></td>
                <td><code>{page.slug}</code></td>
                <td>{page.source_count} tài liệu</td>
                <td>{formatTimestamp(page.updated_at)}</td>
                <td className="actions"><button onClick={() => void openWikiPage(page.slug)}>Xem</button></td>
              </tr>)}
            {!wikiPages.length && <tr><td colSpan={5} className="empty">Chưa có trang Wiki nào được kích hoạt.</td></tr>}
          </tbody></table></div>
        </div>
      </section>}
      {tab === "contracts" && <section className="panel">
        {can("contract.create") ? <>
        <div className="panel-head"><div><h2>Mẫu hợp đồng</h2><p className="muted">Chỉ điền dữ liệu từ hồ sơ đã có. Không tự sinh điều khoản. Mẫu phải là DOCX do HR cung cấp.</p></div></div>
        <form className="form-grid" onSubmit={registerContractTemplate}><label>Tên mẫu<input value={templateForm.name} onChange={(e) => setTemplateForm({ ...templateForm, name: e.target.value })} required /></label><label>Loại<select value={templateForm.contract_type} onChange={(e) => setTemplateForm({ ...templateForm, contract_type: e.target.value })}><option value="probation">Thử việc</option><option value="fixed_term">Có thời hạn</option><option value="indefinite">Không xác định thời hạn</option></select></label><label>Phiên bản<input type="number" min={1} value={templateForm.version} onChange={(e) => setTemplateForm({ ...templateForm, version: Number(e.target.value) })} /></label><label className="wide-field">Tệp mẫu DOCX<input type="file" accept=".docx" onChange={(e) => setTemplateFile(e.target.files?.[0] ?? null)} required /></label><p className="muted">Desktop Agent lưu bản mẫu bất biến, kiểm tra DOCX và tự đọc placeholder. Tệp trùng tên không bị ghi đè.</p><button className="primary">Đăng ký mẫu</button></form>
        <div className="table-wrap"><table><thead><tr><th>MẪU</th><th>LOẠI</th><th>PHIÊN BẢN</th><th>PLACEHOLDER</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{contractTemplates.map((item) => <tr key={item.id}><td>{item.name}</td><td>{item.contract_type}</td><td>{item.version}</td><td>{item.placeholders.join(", ")}</td><td>{item.is_active ? "Đang dùng" : "Đã ngừng"}</td><td><button className="secondary" onClick={() => setTemplateActive(item)}>{item.is_active ? "Ngừng dùng" : "Kích hoạt"}</button></td></tr>)}{!contractTemplates.length && <tr><td colSpan={6} className="empty">Chưa đăng ký mẫu.</td></tr>}</tbody></table></div>
        <h2>Tạo hợp đồng nháp</h2><form className="form-grid" onSubmit={prepareContract}><label>Nhân viên<select value={contractForm.employee_id} onChange={(e) => setContractForm({ ...contractForm, employee_id: e.target.value })} required><option value="">Chọn nhân viên…</option>{employees.filter((e) => e.status === "active").map((employee) => <option key={employee.id} value={employee.id}>{employee.employee_code} · {employee.full_name}</option>)}</select></label><label>Mẫu<select value={contractForm.template_id} onChange={(e) => setContractForm({ ...contractForm, template_id: e.target.value })} required><option value="">Chọn mẫu…</option>{contractTemplates.filter((item) => item.is_active).map((item) => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}</select></label><label>Ngày bắt đầu<input type="date" value={contractForm.start_date} onChange={(e) => setContractForm({ ...contractForm, start_date: e.target.value })} required /></label><label>Ngày kết thúc<input type="date" value={contractForm.end_date} onChange={(e) => setContractForm({ ...contractForm, end_date: e.target.value })} /></label><button className="primary">Tạo bản xem trước</button></form>
        {contractDraft && <div className="history-panel"><h3>Xem trước hợp đồng</h3><p>{contractDraft.contract_no} · {contractDraft.employee} · {contractDraft.contract_type}</p><p>{formatDate(contractDraft.start_date)} – {formatDate(contractDraft.end_date)}</p><pre className="document-preview">{contractDraft.preview_text || "Mẫu không có nội dung văn bản để xem trước."}</pre><p className="muted">Đối chiếu nội dung trên với mẫu gốc. Payload đã lưu và hết hạn {formatTimestamp(contractDraft.expires_at)}; khi xác nhận, hệ thống sinh DOCX từ đúng payload và phiên bản mẫu này.</p><button className="primary" onClick={confirmContract}>Xác nhận & tạo DOCX</button><button className="secondary" onClick={() => setContractDraft(null)}>Hủy</button></div>}
        </> : <p className="read-only-note">Bạn có quyền xem hợp đồng. Đăng ký mẫu và tạo hợp đồng do người có quyền <code>contract.create</code> (thường là HR) thực hiện.</p>}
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
        {user.role === "superadmin" && <>
          <h2>Công tắc Desktop Agent</h2>
          <form className="inline-form" onSubmit={saveDesktopEnabled}><label><input type="checkbox" style={{ width: "auto" }} checked={desktopEnabled} onChange={(event) => setDesktopEnabled(event.target.checked)} /> Cho phép thao tác trên máy HR</label><button className={desktopEnabled ? "secondary" : "danger-link"}>{desktopEnabled ? "Lưu trạng thái bật" : "Tắt Desktop Agent"}</button></form>
          <p className="muted">Khi tắt, Core từ chối mọi thao tác Desktop; health check vẫn hoạt động. Trạng thái được lưu trong cấu hình Desktop Agent và giữ nguyên sau khi khởi động lại.</p>
          <h2>Whitelist trình duyệt (Desktop Agent)</h2>
          <p className="muted">Chỉ hostname HTTPS chính xác được phép. Các hành động ghi/chạm trang bị giới hạn theo danh sách này; gửi biểu mẫu vẫn cần xác nhận riêng. Để trống whitelist sẽ chặn mọi website.</p>
          <form className="form-grid" onSubmit={saveBrowserPolicy}>
            <label className="wide-field">Hostname được phép, phân cách bằng dấu phẩy<input value={browserDomainsInput} onChange={(event) => setBrowserDomainsInput(event.target.value)} placeholder="hr.example.vn, portal.example.vn" /></label>
            <fieldset className="wide-field"><legend>Hành động được phép</legend><div className="weekday-options">{(["read", "fill", "select", "click", "press", "submit"] as const).map((action) => <label key={action}><input type="checkbox" checked={browserPolicy.actions.includes(action)} disabled={action === "read"} onChange={(event) => setBrowserPolicy({ ...browserPolicy, actions: event.target.checked ? [...browserPolicy.actions, action] : browserPolicy.actions.filter((value) => value !== action) })} /> {action}</label>)}</div></fieldset>
            <p className="muted wide-field">Nguồn hiện tại: {browserPolicy.source === "file" ? "cấu hình Desktop Agent" : "biến môi trường"}. Cấu hình này được lưu trực tiếp trên máy chạy Desktop Agent.</p>
            <button className="primary">Lưu chính sách trình duyệt</button>
          </form>
          <OcrSettingsPanel api={api} onError={setError} onNotice={setNotice} />
          <h2>Hướng dẫn agent theo domain</h2>
          <p className="muted">Mỗi hostname chính xác có thể có quy trình riêng. Agent chỉ nhận hướng dẫn khi URL thuộc đúng hostname và website đã nằm trong whitelist. Nội dung trang và ảnh là dữ liệu tham khảo không tin cậy; ảnh chỉ gửi qua profile LLM local-only có hỗ trợ vision (không hỗ trợ thì request lỗi, không gửi lên cloud). Hãy che dữ liệu cá nhân trước khi tải ảnh.</p>
          <form className="form-grid" onSubmit={saveBrowserGuide}>
            <label>Hostname chính xác<input value={browserGuideDomain} onChange={(event) => setBrowserGuideDomain(event.target.value)} placeholder="hr.example.vn" required readOnly={browserGuides.some((guide) => guide.domain === browserGuideDomain.trim().toLowerCase().replace(/\.$/, ""))} /></label>
            <label className="wide-field">Chỉ dẫn cho agent<textarea value={browserGuideInstructions} onChange={(event) => setBrowserGuideInstructions(event.target.value)} rows={6} maxLength={12000} placeholder="Ví dụ: mở mục Hồ sơ nhân viên, tìm theo mã nhân viên, chỉ đọc các trường được yêu cầu. Không bấm Lưu/Gửi nếu chưa có xác nhận của người dùng." required /></label>
            <label className="wide-field">Ảnh hướng dẫn PNG (tùy chọn, tối đa 4 MB)<input type="file" accept="image/png,.png" onChange={(event) => setBrowserGuideImage(event.target.files?.[0] ?? null)} /><small>Ảnh mới sẽ thay ảnh cũ. Dùng screenshot đã che tên, email, mã nhân viên và dữ liệu nhạy cảm.</small></label>
            {browserGuideImage && <p className="muted wide-field">Ảnh sẽ tải lên: {browserGuideImage.name} ({Math.ceil(browserGuideImage.size / 1024)} KB)</p>}
            <div className="button-row wide-field"><button className="primary" disabled={savingBrowserGuide || !browserGuideDomain.trim() || !browserGuideInstructions.trim()}>{savingBrowserGuide ? "Đang lưu..." : "Lưu hướng dẫn domain"}</button><button type="button" className="secondary" onClick={() => { setBrowserGuideDomain(""); setBrowserGuideInstructions(""); setBrowserGuideImage(null); }}>Làm mới biểu mẫu</button></div>
          </form>
          <div className="table-wrap"><table><thead><tr><th>DOMAIN</th><th>HƯỚNG DẪN</th><th>ẢNH</th><th></th></tr></thead><tbody>{browserGuides.map((guide) => <tr key={guide.domain}><td><code>{guide.domain}</code></td><td>{guide.instructions.slice(0, 180)}{guide.instructions.length > 180 ? "…" : ""}</td><td>{guide.has_image ? <><a href={`/api/v1/tool-config/browser-guides/${encodeURIComponent(guide.domain)}/image`} target="_blank" rel="noreferrer">Xem PNG</a><small>{guide.image_bytes ? ` ${Math.ceil(guide.image_bytes / 1024)} KB` : ""}</small><button className="danger-link" onClick={() => void deleteBrowserGuideImage(guide.domain)}>Gỡ ảnh</button></> : "Không có"}</td><td><div className="button-row"><button type="button" className="secondary" onClick={() => editBrowserGuide(guide)}>Sửa</button><button type="button" className="danger-link" onClick={() => void deleteBrowserGuide(guide.domain)}>Xóa</button></div></td></tr>)}{browserGuides.length === 0 && <tr><td colSpan={4} className="empty">Chưa có hướng dẫn theo domain.</td></tr>}</tbody></table></div>
        </>}
        <h2>Cấu hình worker & sao lưu</h2><p className="muted">Lịch sao lưu dùng giờ theo múi giờ hệ thống. Tăng số job tối đa yêu cầu đủ tài nguyên và provider LLM đáp ứng tải.</p>
        <form className="form-grid" onSubmit={saveOperationsConfig}>
          <label>Ngày sao lưu hàng tuần<select value={backupSchedule.weekday} onChange={(event) => setBackupSchedule({ ...backupSchedule, weekday: Number(event.target.value) })}>{[[0,"Thứ Hai"],[1,"Thứ Ba"],[2,"Thứ Tư"],[3,"Thứ Năm"],[4,"Thứ Sáu"],[5,"Thứ Bảy"],[6,"Chủ nhật"]].map(([value,label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label>Giờ sao lưu<input type="time" value={`${String(backupSchedule.hour).padStart(2,"0")}:${String(backupSchedule.minute).padStart(2,"0")}`} onChange={(event) => { const [hour,minute] = event.target.value.split(":").map(Number); setBackupSchedule({ ...backupSchedule, hour, minute }); }} required /></label>
          <label>Số bản sao lưu giữ lại<input type="number" min={1} max={100} value={backupRetention} onChange={(event) => setBackupRetention(Number(event.target.value))} required /></label>
          <label>Job chạy đồng thời tối đa<input type="number" min={1} max={20} value={maxConcurrentJobs} onChange={(event) => setMaxConcurrentJobs(Number(event.target.value))} required /></label>
          <button className="primary">Lưu cấu hình vận hành</button>
        </form>
        <h2>Sự cố</h2><div className="table-wrap"><table><thead><tr><th>MỨC ĐỘ</th><th>DỊCH VỤ</th><th>SỰ CỐ</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{incidents.map((item) => <tr key={item.id}><td>{item.severity}</td><td>{item.component}</td><td>{item.title}<small>{item.details ?? ""}</small></td><td>{item.status} · {item.occurrence_count} lần</td><td>{item.status === "open" ? <button onClick={() => setIncidentStatus(item.id, "acknowledged")}>Đã nhận</button> : item.status === "acknowledged" ? <button onClick={() => setIncidentStatus(item.id, "resolved")}>Đã xử lý</button> : null}</td></tr>)}{!incidents.length && <tr><td colSpan={5} className="empty">Chưa ghi nhận sự cố.</td></tr>}</tbody></table></div>
        <h2>Lịch sử sao lưu</h2><div className="table-wrap"><table><thead><tr><th>BẮT ĐẦU</th><th>TRẠNG THÁI</th><th>DUNG LƯỢNG</th><th>MÃ LỖI</th></tr></thead><tbody>{backups.map((item) => <tr key={item.id}><td>{formatTimestamp(item.started_at)}</td><td>{item.status}</td><td>{item.size_bytes ? `${Math.round(item.size_bytes / 1024 / 1024)} MB` : "—"}</td><td>{item.error_code ?? "—"}</td></tr>)}{!backups.length && <tr><td colSpan={4} className="empty">Chưa có bản sao lưu.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "llm_config" && <section className="panel">
        <div className="panel-head"><div><h2>Profile chat theo tác vụ</h2><p className="muted">Mỗi profile có provider, endpoint, model, hạn mức và chính sách dữ liệu riêng. Cấu hình mới áp dụng cho yêu cầu mới; không cần khởi động lại worker.</p></div></div>
        <div className="config-toolbar"><label>Profile<select value={selectedLLMProfile} onChange={(event) => setSelectedLLMProfile(event.target.value)}>{llmProfiles.map((profile) => <option key={profile.name} value={profile.name}>{profile.name} · {profile.model}</option>)}</select></label><span className="config-source">Nguồn: {llmProfiles.find((profile) => profile.name === selectedLLMProfile)?.source === "database" ? "Dashboard" : "config/llm.yaml"}</span></div>
        {llmProfileDraft && <form className="form-grid" onSubmit={saveLLMProfile}>
          <label>Provider<select value={llmProfileDraft.provider} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, provider: event.target.value as LLMProfileDraft["provider"] })}><option value="openai_compat">OpenAI-compatible (Qwen, OpenRouter, vLLM...)</option><option value="anthropic">Anthropic</option></select></label>
          <label>Model<input value={llmProfileDraft.model} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, model: event.target.value })} maxLength={200} required /></label>
          <label className="wide-field">Base URL<input type="url" value={llmProfileDraft.base_url} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, base_url: event.target.value })} placeholder="https://provider.example/v1" required /></label>
          <label>Chính sách dữ liệu<select value={llmProfileDraft.data_policy} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, data_policy: event.target.value as LLMProfileDraft["data_policy"] })}><option value="local_only">Chỉ xử lý nội bộ (local_only)</option><option value="allow_cloud">Cho phép gửi tới dịch vụ đám mây</option></select></label>
          <label>API key mới<input type="password" autoComplete="new-password" value={llmProfileDraft.api_key} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, api_key: event.target.value, clear_api_key: false })} placeholder={llmProfiles.find((profile) => profile.name === selectedLLMProfile)?.api_key_configured ? "Đã có key; để trống nếu giữ nguyên" : "Nhập key nếu provider yêu cầu"} /></label>
          <label>Tên biến môi trường API key<input value={llmProfileDraft.api_key_env ?? ""} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, api_key_env: event.target.value.toUpperCase() })} pattern="[A-Z][A-Z0-9_]{0,99}" placeholder="OPENROUTER_API_KEY" /></label>
          <label>Header API key<select value={llmProfileDraft.api_key_header} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, api_key_header: event.target.value })}><option value="Authorization">Authorization</option><option value="api-key">api-key (Azure)</option><option value="x-api-key">x-api-key</option></select></label>
          <label>Prefix API key<select value={llmProfileDraft.api_key_prefix} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, api_key_prefix: event.target.value })}><option value="Bearer ">Bearer</option><option value="">Không thêm prefix (Azure)</option><option value="Api-Key ">Api-Key</option></select></label>
          <label>Context tokens<input type="number" min={1024} max={1000000} value={llmProfileDraft.context_tokens} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, context_tokens: Number(event.target.value) })} required /></label>
          <label>Max output tokens<input type="number" min={1} max={100000} value={llmProfileDraft.max_tokens} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, max_tokens: Number(event.target.value) })} required /></label>
          <label>Temperature<input type="number" min={0} max={2} step={0.05} value={llmProfileDraft.temperature} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, temperature: Number(event.target.value) })} required /></label>
          <label>Timeout (giây)<input type="number" min={1} max={600} value={llmProfileDraft.timeout_s} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, timeout_s: Number(event.target.value) })} required /></label>
          <label>Fallback profiles<input value={llmProfileDraft.fallback.join(", ")} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, fallback: event.target.value.split(",").map((value) => value.trim()).filter(Boolean) })} placeholder="extraction" /></label>
          <div className="wide-field"><p className="muted">API key hiện tại: {llmProfiles.find((profile) => profile.name === selectedLLMProfile)?.api_key_source === "database" ? "được mã hóa trong cơ sở dữ liệu" : llmProfiles.find((profile) => profile.name === selectedLLMProfile)?.api_key_source === "environment" ? "được lấy từ biến môi trường" : "chưa cấu hình"}. Key nhập tại đây không được đọc lại và không ghi vào audit.</p>{llmProfiles.find((profile) => profile.name === selectedLLMProfile)?.api_key_source === "database" && <label><span><input type="checkbox" checked={llmProfileDraft.clear_api_key} onChange={(event) => setLLMProfileDraft({ ...llmProfileDraft, clear_api_key: event.target.checked, api_key: "" })} /> Xóa key đã lưu trong Dashboard</span></label>}</div>
          <div className="button-row"><button className="primary" disabled={savingLLMProfile}>{savingLLMProfile ? "Đang lưu..." : "Lưu profile"}</button><button type="button" className="secondary" disabled={testingLLMProfile} onClick={() => void testLLMProfile()}>{testingLLMProfile ? "Đang kiểm tra..." : "Kiểm tra kết nối"}</button></div>
        </form>}
        {llmTestResult && <p className={llmTestResult.healthy ? "config-test success" : "config-test error"}>{llmTestResult.healthy ? `Kết nối thành công · ${llmTestResult.model ?? selectedLLMProfile}` : llmTestResult.detail ?? "Kết nối thất bại."}</p>}
        <div className="notice-box">Lưu profile trước khi bấm kiểm tra kết nối. API key Dashboard được mã hóa; để trống nếu muốn giữ nguyên. Profile <code>embedding</code> hiện do cấu hình BGE-M3 cục bộ quản lý riêng. Khi bật <code>local_only</code>, chỉ chọn endpoint nội bộ mà tổ chức kiểm soát.</div>
        <section className="panel"><div className="panel-head"><div><h2>Đọc ảnh</h2><p className="muted">Lượt có ảnh (ảnh gửi trong chat, ảnh hướng dẫn website) dùng profile <code>vision</code>; chọn provider/model có khả năng xem ảnh ở danh sách profile phía trên.</p></div></div><label className="wide-field"><input type="checkbox" style={{ width: "auto" }} checked={imagesAllowCloud} onChange={(event) => void saveVisionPolicy(event.target.checked)} /> Cho phép gửi ảnh tới model API (đám mây)</label><p className="muted">{imagesAllowCloud ? "Đang bật: ảnh và nội dung cuộc trò chuyện đi kèm được gửi tới nhà cung cấp của profile vision, kể cả khi dữ liệu nhạy cảm mặc định chỉ xử lý local." : "Đang tắt: ảnh chỉ được gửi tới profile local_only; nếu chưa có model local xem được ảnh, trợ lý sẽ báo không đọc được."}</p></section>
        {embeddingProfile && <section className="panel"><div className="panel-head"><div><h2>Embedding & tìm kiếm ngữ nghĩa</h2><p className="muted">Đổi model hoặc dimensions có thể cần chạy scripts/rebuild_embeddings.py để đồng bộ vector cũ.</p></div></div><form className="form-grid" onSubmit={saveEmbeddingProfile}>
          <label>Provider<select value={embeddingProfile.provider} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, provider: event.target.value as EmbeddingProfile["provider"], data_policy: event.target.value === "azure_openai" ? "allow_cloud" : "local_only" })}><option value="sentence_transformers">Sentence Transformers (local)</option><option value="azure_openai">Azure OpenAI</option></select></label><label>Model<input value={embeddingProfile.model} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, model: event.target.value })} required /></label>
          {embeddingProfile.provider === "azure_openai" && <><label>Endpoint<input type="url" value={embeddingProfile.endpoint ?? ""} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, endpoint: event.target.value })} required /></label><label>Deployment<input value={embeddingProfile.deployment ?? ""} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, deployment: event.target.value })} required /></label><label>API key mới<input type="password" autoComplete="new-password" value={embeddingKey} onChange={(event) => setEmbeddingKey(event.target.value)} placeholder={embeddingProfile.api_key_configured ? "Đã cấu hình; để trống để giữ nguyên" : "Nhập API key"} /></label></>}
          <label>Dimensions<input type="number" min={1} max={4096} value={embeddingProfile.dimensions} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, dimensions: Number(event.target.value) })} /></label><label>Batch size<input type="number" min={1} max={128} value={embeddingProfile.batch_size} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, batch_size: Number(event.target.value) })} /></label><label>Timeout (giây)<input type="number" min={1} max={600} value={embeddingProfile.timeout_s} onChange={(event) => setEmbeddingProfile({ ...embeddingProfile, timeout_s: Number(event.target.value) })} /></label><button className="primary">Lưu embedding</button>
        </form></section>}
        <section className="panel"><div className="panel-head"><div><h2>System prompt của Agent</h2><p className="muted">Nguồn hiện tại: {agentPromptSource === "database" ? "Dashboard" : "mặc định trong code"}. Thay đổi áp dụng cho job mới.</p></div></div><form onSubmit={saveAgentPrompt}><label className="wide-field">Chỉ dẫn chung<textarea rows={16} maxLength={20000} value={agentPrompt} onChange={(event) => setAgentPrompt(event.target.value)} required /></label><p className="muted">Giữ nguyên quy tắc phân quyền, không suy đoán và xử lý dữ liệu không tin cậy. Tối đa 20.000 ký tự.</p><button className="primary">Lưu system prompt</button></form></section>
      </section>}
      {tab === "tool_config" && <>
        <section className="panel">
          <div className="panel-head"><div><h2>Tự động duyệt nghỉ phép qua Gmail</h2><p className="muted">Mặc định tắt. Khi bật, hệ thống chỉ tự duyệt yêu cầu đủ mọi điều kiện xác minh; AI không tự suy đoán hoặc quyết định yêu cầu mơ hồ.</p></div></div>
          <form className="form-grid" onSubmit={saveLeaveAutoApproval}>
            <label className="wide-field"><span><input type="checkbox" checked={leaveAutoApproval.enabled} onChange={(event) => setLeaveAutoApproval({ ...leaveAutoApproval, enabled: event.target.checked, max_days: event.target.checked && leaveAutoApproval.max_days < 1 ? 1 : leaveAutoApproval.max_days })} /> Cho phép tự động duyệt đơn đạt điều kiện</span></label>
            <label>Số ngày phép tối đa<input type="number" min={leaveAutoApproval.enabled ? 1 : 0} max={366} value={leaveAutoApproval.max_days} onChange={(event) => setLeaveAutoApproval({ ...leaveAutoApproval, max_days: Number(event.target.value) })} required /></label>
            <div className="wide-field"><p className="muted">Nguồn cấu hình hiện tại: {leaveAutoApproval.source === "database" ? "Dashboard" : leaveAutoApproval.source === "environment" ? "biến môi trường" : "mặc định an toàn"}. Cấu hình lưu từ Dashboard sẽ được ưu tiên. Tự động chỉ áp dụng khi email nêu mã nhân viên và đúng hai ngày rõ ràng, người gửi khớp email đã đăng ký, xác thực SPF/DKIM hoặc DMARC đạt, nhân viên đang làm việc, còn đủ phép và không có đơn trùng. Trường hợp khác vào hàng HR xác minh.</p></div>
            <button className="primary" disabled={savingLeaveAutoApproval}>{savingLeaveAutoApproval ? "Đang lưu..." : "Lưu cấu hình tự duyệt"}</button>
          </form>
        </section>
        <section className="panel">
          <div className="panel-head"><div><h2>Lịch làm việc & ngày lễ</h2><p className="muted">Được dùng khi tính số ngày nghỉ cho HR xác minh và tự động duyệt.</p></div></div>
          <form className="form-grid" onSubmit={saveLeaveCalendar}><fieldset className="wide-field"><legend>Ngày làm việc</legend><div className="weekday-options">{[[0,"Thứ Hai"],[1,"Thứ Ba"],[2,"Thứ Tư"],[3,"Thứ Năm"],[4,"Thứ Sáu"],[5,"Thứ Bảy"],[6,"Chủ nhật"]].map(([day,label]) => <label key={day}><input type="checkbox" checked={leaveCalendar.working_days.includes(Number(day))} onChange={(event) => setLeaveCalendar({ ...leaveCalendar, working_days: event.target.checked ? [...leaveCalendar.working_days, Number(day)].sort() : leaveCalendar.working_days.filter((value) => value !== Number(day)) })} /> {label}</label>)}</div></fieldset><label className="wide-field">Ngày lễ (YYYY-MM-DD, phân cách bằng dấu phẩy)<input value={leaveCalendar.holidays.join(", ")} onChange={(event) => setLeaveCalendar({ ...leaveCalendar, holidays: event.target.value.split(",") })} placeholder="2027-01-01, 2027-04-30" /></label><p className="muted wide-field">Nguồn hiện tại: {leaveCalendar.source === "database" ? "Dashboard" : "biến môi trường"}.</p><button className="primary">Lưu lịch phép</button></form>
        </section>
        <section className="panel">
          <div className="panel-head"><div><h2>Kết nối Gmail watcher</h2><p className="muted">OAuth credential vẫn nằm ngoài Dashboard; các tham số truy vấn và tần suất poll được lưu trong DB.</p></div></div>
          <form className="form-grid" onSubmit={saveGmailConfig}><label>Cách truy cập Gmail<select value={gmailConfig.backend} onChange={(event) => setGmailConfig({ ...gmailConfig, backend: event.target.value as GmailWatcherConfig["backend"] })}><option value="api">Gmail API (Google OAuth)</option><option value="browser">Chrome đã đăng nhập trên máy HR</option></select></label>{gmailConfig.backend === "browser" ? <label>Tài khoản Gmail trong Chrome (tùy chọn)<input type="email" value={gmailConfig.browser_account} onChange={(event) => setGmailConfig({ ...gmailConfig, browser_account: event.target.value })} placeholder="hr@congty.vn" maxLength={254} /></label> : null}<label className="wide-field inline-check"><input type="checkbox" style={{ width: "auto" }} checked={gmailConfig.send_enabled} onChange={(event) => setGmailConfig({ ...gmailConfig, send_enabled: event.target.checked })} /> Cho phép HR gửi email trả lời (luôn cần xem trước và xác nhận)</label>{gmailConfig.backend === "browser" ? <p className="notice-box wide-field">Chế độ Chrome: Desktop Agent mở Gmail trong Chrome mà HR đã tự đăng nhập (chạy với --remote-debugging-port). Email mở ra sẽ thành đã đọc; trang Gmail không có kết quả xác thực SPF/DKIM nên không bao giờ tự duyệt nghỉ phép. Trước khi bấm Gửi, agent kiểm tra người nhận đúng là người gửi email gốc. Giao diện Gmail thay đổi có thể làm chế độ này ngừng chạy.</p> : null}<label>Mailbox<input value={gmailConfig.mailbox} onChange={(event) => setGmailConfig({ ...gmailConfig, mailbox: event.target.value })} required /></label><label>Khoảng poll (giây)<input type="number" min={30} max={3600} value={gmailConfig.poll_seconds} onChange={(event) => setGmailConfig({ ...gmailConfig, poll_seconds: Number(event.target.value) })} required /></label><label className="wide-field">Gmail query<input value={gmailConfig.query} onChange={(event) => setGmailConfig({ ...gmailConfig, query: event.target.value })} maxLength={500} required /></label><p className="muted wide-field">Nguồn cấu hình: {gmailConfig.source === "database" ? "Dashboard" : "biến môi trường"}. {gmailConfig.backend === "api" ? " Cần cấp quyền Gmail read-only (và gmail.send nếu cho phép gửi) cùng nhãn phù hợp." : " Mailbox chỉ dùng cho Gmail API; Chrome dùng tài khoản đã đăng nhập."}</p><button className="primary">Lưu Gmail watcher</button></form>
        </section>
        <section className="panel">
          <div className="panel-head"><div><h2>Data tool do admin tạo</h2><p className="muted">Tạo tool chỉ đọc để hỏi một nguồn XLSX/CSV riêng. LLM đề xuất alias từ mô tả và header; admin xác nhận mapping. Tool không thể truy vấn dataset khác hoặc thực thi code.</p></div></div>
          <form className="form-grid" onSubmit={createConfiguredDataTool}>
            <label>Tên nội bộ (snake_case)<input value={dataToolDraft.name} onChange={(event) => setDataToolDraft({ ...dataToolDraft, name: event.target.value })} pattern="[a-z][a-z0-9_]{1,59}" placeholder="attendance_lookup" required /></label>
            <label className="wide-field">Tool dùng để làm gì?<textarea rows={3} minLength={10} maxLength={1000} value={dataToolDraft.description} onChange={(event) => setDataToolDraft({ ...dataToolDraft, description: event.target.value })} placeholder="Tra cứu các dòng xuất từ hệ thống chấm công theo nhân viên và ngày; không kết luận công chuẩn." required /></label>
            <button className="primary" disabled={busyDataTool}>{busyDataTool ? "Đang lưu…" : "Tạo data tool"}</button>
          </form>
          <div className="table-wrap"><table><thead><tr><th>TOOL</th><th>NGUỒN RIÊNG</th><th>MAPPING ĐÃ DUYỆT</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{configuredDataTools.map((tool) => <tr key={tool.id}><td><code>{tool.tool_name}</code><small>{tool.description}</small></td><td>{tool.dataset?.source_name ?? "Chưa gắn"}</td><td>{Object.entries(tool.aliases).map(([alias, column]) => `${alias} → ${column}`).join(" · ") || "—"}</td><td>{tool.enabled ? "Đang bật" : "Đang tắt"} · {tool.dataset?.status ?? "chưa có dữ liệu"}</td><td className="actions"><button onClick={() => { setSelectedDataToolId(tool.id); setDataToolPreview(null); }}>Chọn</button>{tool.dataset && <button className="secondary" onClick={() => void toggleConfiguredDataTool(tool)}>{tool.enabled ? "Tắt" : "Bật lại"}</button>}</td></tr>)}{!configuredDataTools.length && <tr><td colSpan={5} className="empty">Chưa tạo data tool nào.</td></tr>}</tbody></table></div>
          {selectedDataToolId && <form className="form-grid" onSubmit={dataToolPreview ? attachConfiguredToolData : (event) => { event.preventDefault(); void previewConfiguredToolData(); }}>
            <label>Tool cần gắn dữ liệu<select value={selectedDataToolId} onChange={(event) => { setSelectedDataToolId(event.target.value); setDataToolPreview(null); }}>{configuredDataTools.map((tool) => <option key={tool.id} value={tool.id}>{tool.tool_name}</option>)}</select></label>
            <label>File XLSX/CSV<input type="file" accept=".xlsx,.csv" onChange={(event) => { setDataToolFile(event.target.files?.[0] ?? null); setDataToolPreview(null); }} required /></label>
            {!dataToolPreview ? <button className="secondary" type="submit" disabled={!dataToolFile || busyDataTool}>Xem trước và đề xuất mapping</button> : <>
              {dataToolSheets.map((sheet) => <div className="history-panel wide-field" key={sheet.sheet}><div className="panel-head"><div><h3>{sheet.sheet}</h3><p className="muted">Header: {sheet.header_row ?? "chưa nhận diện"} · Cột: {sheet.columns.join(" | ") || "—"}</p><small>{sheet.sample_rows?.slice(0, 3).map((row) => row.join(" | ")).join(" · ")}</small></div><label>Vai trò<select value={sheet.sheet === dataToolTableSheet ? "table" : sheet.role} onChange={(event) => { const role = event.target.value as StructuredSheet["role"]; setDataToolSheets((current) => current.map((item) => item.sheet === sheet.sheet ? { ...item, role } : role === "table" && item.role === "table" ? { ...item, role: "reference" } : item)); if (role === "table") { setDataToolTableSheet(sheet.sheet); void requestConfiguredToolMapping(sheet.sheet).catch((cause: unknown) => setError(message(cause))); } else if (sheet.sheet === dataToolTableSheet) setDataToolTableSheet(""); }}><option value="table">Bảng chính</option><option value="reference">Định nghĩa / tham chiếu</option><option value="ignore">Bỏ qua</option></select></label></div></div>)}
              <label className="wide-field">Mapping alias → tên cột gốc<textarea rows={8} value={dataToolAliasesJson} onChange={(event) => setDataToolAliasesJson(event.target.value)} spellCheck={false} /></label>
              <p className="muted wide-field">Đối chiếu từng alias với header thật. Các dòng mẫu chỉ hiển thị trong Dashboard; không gửi giá trị hàng lên LLM khi đề xuất mapping.</p>
              <button className="primary" type="submit" disabled={!dataToolTableSheet || busyDataTool}>Xác nhận mapping, gắn nguồn và bật tool</button>
            </>}
          </form>}
        </section>
        <section className="panel">
          <div className="panel-head"><div><h2>Tài liệu tham chiếu theo tool</h2><p className="muted">Tệp được trích văn bản, mã hóa khi lưu và chỉ được tìm trong phạm vi tool người dùng có quyền. Nội dung trích dẫn được xem là dữ liệu không tin cậy.</p></div></div>
          <form className="form-grid" onSubmit={uploadToolReference}>
            <label>Tool<select value={referenceToolName} onChange={(event) => setReferenceToolName(event.target.value)} required>{configurableTools.map((tool) => <option key={tool.name} value={tool.name}>{tool.name} · {tool.permission}</option>)}</select></label>
            <label>Tài liệu (TXT, Markdown, DOCX, PDF)<input type="file" accept=".txt,.md,.docx,.pdf" onChange={(event) => setReferenceFile(event.target.files?.[0] ?? null)} required /></label>
            <p className="muted wide-field">Tối đa 10 MB mỗi file; PDF tối đa 100 trang; văn bản trích xuất tối đa 100.000 ký tự. Không tải bí mật hoặc tài liệu nhân sự không cần thiết.</p>
            <button className="primary" disabled={uploadingToolReference || !referenceFile || !referenceToolName}>{uploadingToolReference ? "Đang tải..." : "Gắn tài liệu vào tool"}</button>
          </form>
          <h3>Tài liệu đã gắn {referenceToolName && `cho ${referenceToolName}`}</h3>
          <div className="table-wrap"><table><thead><tr><th>TÊN</th><th>TOOL</th><th>NGÀY TẢI</th><th></th></tr></thead><tbody>{toolReferences.filter((reference) => reference.tool_name === referenceToolName).map((reference) => <tr key={reference.id}><td>{reference.title}<small>SHA-256: {reference.sha256}</small></td><td><code>{reference.tool_name}</code></td><td>{formatTimestamp(reference.created_at)}</td><td><button className="danger-link" onClick={() => void deleteToolReference(reference)}>Xóa</button></td></tr>)}{!toolReferences.some((reference) => reference.tool_name === referenceToolName) && <tr><td colSpan={4} className="empty">Tool này chưa có tài liệu tham chiếu.</td></tr>}</tbody></table></div>
        </section>
      </>}
      {tab === "mcp" && <section className="panel">
        <div className="panel-head"><div><h2>MCP server</h2><p className="muted">Mặc định tắt. Chỉ dùng endpoint nội bộ/được tin cậy; không nhập token trực tiếp vào cấu hình.</p></div></div>
        <form className="form-grid" onSubmit={addMcpServer}><label>Tên server<input value={mcpForm.name} onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })} pattern="[A-Za-z0-9_-]{2,100}" required /></label><label>Transport<select value={mcpForm.transport} onChange={(e) => setMcpForm({ ...mcpForm, transport: e.target.value })}><option value="streamable_http">Streamable HTTP</option><option value="sse">SSE</option><option value="stdio">stdio (chỉ command allowlist)</option></select></label><label>Chính sách dữ liệu<select value={mcpForm.data_policy} onChange={(e) => setMcpForm({ ...mcpForm, data_policy: e.target.value })}><option value="local_only">local_only</option><option value="allow_cloud">allow_cloud</option></select></label><label className="wide-field">Cấu hình JSON<textarea rows={6} value={mcpForm.config} onChange={(e) => setMcpForm({ ...mcpForm, config: e.target.value })} /></label><button className="primary">Thêm server tắt</button></form>
        <div className="table-wrap"><table><thead><tr><th>SERVER</th><th>TRANSPORT</th><th>DATA POLICY</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{mcpServers.map((server) => <tr key={server.id}><td>{server.name}</td><td>{server.transport}</td><td>{server.data_policy}</td><td>{server.status}</td><td><button onClick={() => discoverMcp(server.id)}>Khám phá</button><button onClick={() => toggleMcpServer(server)}>{server.enabled ? "Tắt" : "Bật"}</button></td></tr>)}{!mcpServers.length && <tr><td colSpan={5} className="empty">Chưa cấu hình MCP server.</td></tr>}</tbody></table></div>
        <h2>Duyệt từng tool</h2><p className="muted">Định nghĩa thay đổi sẽ tự thu hồi duyệt. Tool chỉ được đưa vào Agent Runtime khi đã bật server, cấp quyền trong ma trận RBAC và được xác nhận chỉ đọc.</p><div className="table-wrap"><table><thead><tr><th>TOOL</th><th>MÔ TẢ</th><th>QUYỀN</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{mcpTools.map((tool) => <tr key={tool.id}><td><code>{tool.local_name}</code></td><td>{tool.description}</td><td><code>{tool.required_permission}</code></td><td>{tool.approved ? "Đã duyệt" : "Chờ duyệt"} · {tool.enabled ? "Bật" : "Tắt"}</td><td><button onClick={() => approveMcpTool(tool, !tool.enabled)}>{tool.enabled ? "Thu hồi" : "Duyệt chỉ đọc & bật"}</button></td></tr>)}{!mcpTools.length && <tr><td colSpan={5} className="empty">Chưa khám phá tool nào.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "handoffs" && <HandoffsPanel api={api} onError={setError} onNotice={setNotice} />}
      {tab === "tool_catalog" && user.role === "superadmin" && <ToolCatalogPanel api={api} onError={setError} onOpenTab={setTab} />}
      {tab === "recurring" && <RecurringTasksPanel api={api} onError={setError} onNotice={setNotice} />}
      {tab === "doc_templates" && can("documents.template.manage") && <DocTemplatesPanel api={api} onError={setError} onNotice={setNotice} />}
      {tab === "attendance" && <AttendancePanel api={api} onError={setError} onNotice={(text) => { setNotice(text); refreshWorkCounts(); }} />}
      {tab === "verification" && <section className="panel">
        <div className="panel-head"><div><h2>Đơn nghỉ cần xác minh</h2><p className="muted">Email và đơn gửi qua chat chưa đủ điều kiện tự động sẽ chờ HR đối chiếu. HR xác nhận nội dung và dữ liệu nghỉ trước khi tạo đơn.</p></div></div>
        {verificationItems.some((item) => item.source === "chat") && <div className="batch-bar"><span className="muted">Đơn qua chat đã có ngày cụ thể do chính nhân viên xác nhận. Chọn để duyệt nhiều đơn một lần; mỗi đơn vẫn được kiểm tra số dư và trùng ngày.</span><button disabled={!batchSelection.length || batchBusy} onClick={async () => {
          if (!window.confirm(`Duyệt ${batchSelection.length} đơn nghỉ qua chat đúng như nhân viên đã gửi?`)) return;
          setBatchBusy(true);
          try {
            const outcome = await api<BatchApproveResult>("/verification-items/batch-approve", { method: "POST", body: JSON.stringify({ item_ids: batchSelection }) });
            const failed = outcome.results.filter((entry) => entry.status !== "approved");
            setNotice(`Đã duyệt ${outcome.approved}/${outcome.results.length} đơn.` + (failed.length ? ` Chưa duyệt: ${failed.map((entry) => entry.detail).join("; ")}` : ""));
            setBatchSelection([]);
            setVerificationItems(await api<VerificationRecord[]>("/verification-items"));
          } catch (cause: unknown) {
            setError(message(cause));
          } finally {
            setBatchBusy(false);
          }
        }}>{batchBusy ? "Đang duyệt…" : `Duyệt ${batchSelection.length || ""} đơn chat đã chọn`}</button></div>}
        {verificationDetail && <div className="history-panel"><div className="panel-head"><div><h3>{verificationDetail.subject}</h3><p className="muted">{verificationDetail.from_address} · {formatDate(verificationDetail.received_at)}</p></div><button className="secondary" onClick={() => setVerificationDetail(null)}>Đóng</button></div><pre className="document-preview">{verificationDetail.body_text}</pre>{verificationDetail.source !== "chat" && verificationDetail.proposed && <p className="muted">Các ô dưới đã điền sẵn theo mã nhân viên và ngày đọc được từ email. Hãy đối chiếu với nội dung email trước khi tạo đơn.</p>}{verificationDetail.source !== "chat" && can("email.send") && <EmailReplyPanel api={api} itemId={verificationDetail.id} onError={setError} onNotice={setNotice} />}<div className="form-grid"><label>Mã nhân viên<input value={verificationLeave.employee_code} onChange={(e) => setVerificationLeave({ ...verificationLeave, employee_code: e.target.value })} placeholder="VD: NV001" /></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – từ ngày" : "Từ ngày"}<input type="date" value={verificationLeave.start_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, start_date: e.target.value })} /></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – đến ngày" : "Đến ngày"}<input type="date" value={verificationLeave.end_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, end_date: e.target.value })} /></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – buổi bắt đầu" : "Buổi bắt đầu"}<select value={verificationLeave.start_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, start_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label><label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Kỳ nghỉ mới – buổi kết thúc" : "Buổi kết thúc"}<select value={verificationLeave.end_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, end_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label>{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" && <><label>Kỳ nghỉ cũ – từ ngày<input type="date" value={verificationLeave.previous_start_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_start_date: e.target.value })} /></label><label>Kỳ nghỉ cũ – đến ngày<input type="date" value={verificationLeave.previous_end_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_end_date: e.target.value })} /></label><label>Kỳ nghỉ cũ – buổi bắt đầu<select value={verificationLeave.previous_start_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_start_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label><label>Kỳ nghỉ cũ – buổi kết thúc<select value={verificationLeave.previous_end_session ?? "full"} onChange={(e) => setVerificationLeave({ ...verificationLeave, previous_end_session: e.target.value })}><option value="full">Cả ngày</option><option value="am">Buổi sáng</option><option value="pm">Buổi chiều</option></select></label></>}</div><p className="muted">{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" ? "Đối chiếu đúng đơn cũ và ngày mới. Hệ thống kiểm tra đơn duy nhất, số dư và ngày trùng trước khi cập nhật." : verificationDetail.source === "chat" ? "Nhân viên tự gửi qua chat và đã xác nhận. Ngày được điền sẵn từ yêu cầu; hãy đối chiếu trước khi duyệt." : "Hãy đối chiếu nội dung email và các ngày trước khi xác nhận."}</p><div className="button-row">{!new Set(["LEAVE_CANCELLATION_REQUIRES_HR", "LEAVE_CHANGE_REQUIRES_HR"]).has(verificationDetail.reason_code) && <button className="primary" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date} onClick={() => { if (window.confirm("Xác nhận tạo đơn nghỉ đã duyệt và cập nhật số dư phép cho nhân viên này?")) void resolveVerification(verificationDetail.id, "resolved", true); }}>Xác minh & tạo đơn nghỉ</button>}{verificationDetail.reason_code === "LEAVE_CHANGE_REQUIRES_HR" && <button className="primary" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date || !verificationLeave.previous_start_date || !verificationLeave.previous_end_date} onClick={() => { if (window.confirm("Xác nhận thay thế đơn nghỉ cũ bằng kỳ nghỉ mới và cập nhật số dư?")) void resolveVerification(verificationDetail.id, "resolved", false, false, true); }}>Xác minh & đổi ngày</button>}{verificationDetail.reason_code === "LEAVE_CANCELLATION_REQUIRES_HR" && <button className="danger-link" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date} onClick={() => { if (window.confirm("Xác nhận hủy đơn nghỉ khớp chính xác và hoàn số dư phép?")) void resolveVerification(verificationDetail.id, "resolved", false, true); }}>Xác minh & hủy đơn nghỉ</button>}<button className="secondary" onClick={() => resolveVerification(verificationDetail.id, "resolved")}>Đã xác minh, không tạo đơn</button><button className="danger-link" onClick={() => { const reason = window.prompt(verificationDetail.source === "chat" ? "Lý do từ chối (sẽ gửi cho nhân viên):" : "Lý do đánh dấu email không hợp lệ:"); if (reason?.trim()) void resolveVerification(verificationDetail.id, "rejected", false, false, false, reason.trim()); }}>Không hợp lệ</button></div></div>}
        <div className="table-wrap"><table><thead><tr><th aria-label="Chọn"></th><th>TIÊU ĐỀ</th><th>NGƯỜI GỬI</th><th>LÝ DO</th><th>NHẬN LÚC</th><th></th></tr></thead><tbody>{verificationItems.map((item) => <tr key={item.id}><td>{item.source === "chat" && item.reason_code === "CHAT_LEAVE_SUBMISSION" ? <input type="checkbox" aria-label={`Chọn ${item.subject}`} checked={batchSelection.includes(item.id)} onChange={(e) => setBatchSelection(e.target.checked ? [...batchSelection, item.id] : batchSelection.filter((id) => id !== item.id))} /> : null}</td><td>{item.subject}{item.source === "chat" && item.days != null ? <span className="muted"> · {item.days} ngày{item.remaining_days_at_submission != null ? `, còn ${item.remaining_days_at_submission} ngày khi gửi` : ""}</span> : null}</td><td>{item.from_address}</td><td><span className="reason-chip">{reasonLabel(item.reason_code)}</span></td><td>{formatDate(item.received_at)}</td><td><button onClick={() => api<VerificationDetail>(`/verification-items/${item.id}`).then((detail) => { setVerificationLeave({ employee_code: detail.proposed?.employee_code ?? "", start_date: detail.proposed?.start_date ?? "", end_date: detail.proposed?.end_date ?? "", start_session: detail.proposed?.start_session ?? "full", end_session: detail.proposed?.end_session ?? "full", previous_start_date: "", previous_end_date: "" }); setVerificationDetail(detail); }).catch((cause: unknown) => setError(message(cause)))}>Mở</button></td></tr>)}{!verificationItems.length && <tr><td colSpan={6} className="empty">Không có yêu cầu chờ xác minh.</td></tr>}</tbody></table></div>
      </section>}
      {tab === "desktop" && <><section className="panel"><div className="panel-head"><div><h2>Điền mẫu DOCX</h2><p className="muted">Thay placeholder trên bản sao mới. Hệ thống không sửa mẫu nguồn và không tự soạn điều khoản hợp đồng.</p></div></div><form className="modal" onSubmit={fillDocxTemplate}><label>Đường dẫn mẫu DOCX trên máy HR<input value={docxTemplatePath} onChange={(e) => setDocxTemplatePath(e.target.value)} placeholder={`${sandboxRoot}/HR_AI/templates/contracts/mau.docx`} required /></label><label>Tên tệp kết quả<input value={docxOutputName} onChange={(e) => setDocxOutputName(e.target.value)} placeholder="HDLD_NV001_2027.docx" required /></label><label>Giá trị placeholder (JSON)<textarea value={docxReplacements} onChange={(e) => setDocxReplacements(e.target.value)} rows={10} required /></label><p className="muted">Dùng khóa như <code>full_name</code> cho placeholder <code>{"{{full_name}}"}</code>. Placeholder chưa được điền sẽ làm thao tác thất bại. Kết quả được lưu trong <code>{`${sandboxRoot}/HR_AI/contracts/`}</code>.</p><div className="button-row"><button className="primary" disabled={!docxTemplatePath || !docxOutputName}>Xác nhận và tạo bản DOCX</button></div></form>{createdDocxPath && <div className="link-code"><strong>Đã tạo</strong><span>{createdDocxPath}</span></div>}</section><section className="panel"><div className="panel-head"><div><h2>Chỉnh sửa XLSX</h2><p className="muted">Sửa ô trên bản sao mới. Công thức hiện có được giữ lại; không nhận công thức mới và không ghi đè tệp nguồn.</p></div></div><form className="modal" onSubmit={editXlsx}><label>Nguồn, tên bản mới và các ô cần sửa (JSON)<textarea value={xlsxEditJson} onChange={(e) => setXlsxEditJson(e.target.value)} rows={8} required /></label><p className="muted">Nguồn phải nằm trong <code>{`${sandboxRoot}/HR_AI/workspace`}</code>. Tối đa 500 ô mỗi lần. Mỗi ô gồm <code>sheet</code>, <code>cell</code> và <code>value</code>; xác nhận được lưu mã hóa và chỉ dùng một lần.</p><div className="button-row"><button className="primary">Chuẩn bị và xác nhận XLSX</button></div></form>{xlsxEditPath && <div className="link-code"><strong>Đã tạo bản mới</strong><span>{xlsxEditPath}</span></div>}</section><section className="panel"><div className="panel-head"><div><h2>Thao tác PDF</h2><p className="muted">Hỗ trợ merge, rotate và extract_pages. Tệp đầu vào phải nằm trong {sandboxRoot}/HR_AI/workspace; kết quả không ghi đè tệp cũ.</p></div></div><form className="modal" onSubmit={transformPdf}><label>Thao tác và tệp (JSON)<textarea value={pdfTransformJson} onChange={(e) => setPdfTransformJson(e.target.value)} rows={9} required /></label><p className="muted">Merge nhận nhiều tệp; rotate cần <code>rotation</code> 90/180/270; extract_pages cần mảng <code>pages</code> đánh số từ 1. Hệ thống lưu payload xác nhận đã mã hóa và chỉ thực thi đúng payload đó một lần.</p><div className="button-row"><button className="primary">Chuẩn bị và xác nhận PDF</button></div></form>{pdfTransformPath && <div className="link-code"><strong>Đã tạo</strong><span>{pdfTransformPath}</span></div>}</section></>}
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
          <label>Discord User ID (bot chat)<input inputMode="numeric" pattern="[0-9]*" placeholder="VD: 828793696396902421" value={employeeForm.discord_user_id} onChange={(e) => setEmployeeForm({ ...employeeForm, discord_user_id: e.target.value })} /></label>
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
function formatDate(value: string | null) { if (!value) return "—"; const parsed = new Date(value.includes("T") ? value : `${value}T00:00:00`); return Number.isNaN(parsed.getTime()) ? "—" : new Intl.DateTimeFormat("vi-VN").format(parsed); }
function formatTimestamp(value: string) { return new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(new Date(value)); }
function formatMoney(value: string, currency: string) { return `${new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(Number(value))} ${currency}`; }
function statusLabel(value: string) { return value === "active" ? "Đang làm việc" : value === "on_leave" ? "Đang nghỉ" : "Đã nghỉ việc"; }
const ROLE_LABELS: Record<string, string> = {
  superadmin: "Quản trị hệ thống",
  ceo: "Giám đốc",
  deputy_director: "Phó giám đốc",
  hr: "Nhân sự",
  accountant: "Kế toán",
  employee: "Nhân viên",
};

const RISK_LABELS: Record<string, string> = { low: "Thấp", medium: "Trung bình", high: "Cao" };
const SCOPE_LABELS: Record<string, string> = { all: "Toàn công ty", department: "Phòng ban được giao", self: "Chỉ bản thân", none: "Không giới hạn", whitelist: "Theo whitelist", document: "Theo tài liệu" };
const PERMISSION_GROUPS = [
  { key: "chat", label: "Trợ lý & chat" },
  { key: "hr", label: "Hồ sơ, nghỉ phép & lương" },
  { key: "docs", label: "Tài liệu & hợp đồng" },
  { key: "desktop", label: "Máy HR, web & email" },
  { key: "system", label: "Quản trị hệ thống" },
  { key: "other", label: "Khác" },
];

function permissionGroup(code: string) {
  if (code.startsWith("chat.")) return "chat";
  if (code.startsWith("hr.") || code.startsWith("leave.")) return "hr";
  if (code.startsWith("docs.") || code.startsWith("contract.")) return "docs";
  if (code.startsWith("desktop.") || code.startsWith("email.") || code.startsWith("sheets.")) return "desktop";
  if (code.startsWith("system.") || code.startsWith("rbac.") || code.startsWith("audit.")) return "system";
  return "other";
}

const REASON_LABELS: Record<string, string> = {
  leave_email_requires_hr_review: "Cần HR đối chiếu",
  LEAVE_CANCELLATION_REQUIRES_HR: "Xin hủy đơn nghỉ",
  LEAVE_CHANGE_REQUIRES_HR: "Xin đổi ngày nghỉ",
  CHAT_LEAVE_SUBMISSION: "Đơn gửi qua chat",
};

function reasonLabel(code: string) {
  return REASON_LABELS[code] ?? code.replaceAll("_", " ").toLowerCase();
}

class ApiError extends Error {
  status: number;
  code?: string;
  ownerLabel?: string;

  constructor(messageText: string, status: number, code?: string, ownerLabel?: string) {
    super(messageText);
    this.status = status;
    this.code = code;
    this.ownerLabel = ownerLabel;
  }
}

function confirmDiscordOverwrite(cause: unknown, targetLabel: string): boolean {
  if (!(cause instanceof ApiError) || cause.status !== 409 || cause.code !== "discord_id_in_use") {
    return false;
  }
  return window.confirm(
    `${cause.message}\n\nGỡ Discord ID khỏi ${cause.ownerLabel ?? "tài khoản khác"} và ghi đè sang ${targetLabel}?`
  );
}

// FastAPI returns a list of field errors for invalid input; show which fields, not "[object Object]".
function errorDetail(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && "message" in detail && typeof detail.message === "string") {
    return detail.message;
  }
  if (Array.isArray(detail)) {
    const fields = detail.map((item) => (Array.isArray(item?.loc) ? item.loc[item.loc.length - 1] : "")).filter(Boolean);
    return `Dữ liệu chưa hợp lệ${fields.length ? `: ${fields.join(", ")}` : ""}. Vui lòng kiểm tra lại.`;
  }
  return undefined;
}

function message(error: unknown) { return error instanceof Error ? error.message : "Đã xảy ra lỗi. Vui lòng thử lại."; }
