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
type LeaveRequestRecord = { id: string; start_date: string; end_date: string; start_session: string; end_session: string; days: number; reason: string | null; status: string; created_by: string; notified_at: string | null };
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
  role_id: string | null;
  role_code: string | null;
  is_active: boolean;
};
type EffectivePermission = { permission_code: string; allowed: boolean; reason: string; effective_scope: string | null };
type TelegramLinkCode = { code: string; expires_at: string };
type VerificationRecord = { id: string; reason_code: string; subject: string; from_address: string; received_at: string; created_at: string };
type VerificationDetail = { id: string; status: string; reason_code: string; subject: string; from_address: string; received_at: string; body_text: string };
type DocumentRecord = { id: string; title: string; document_no: string | null; version: string | null; status: string; source_name: string; effective_from: string | null; effective_to: string | null; created_at: string };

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
  const [verificationItems, setVerificationItems] = useState<VerificationRecord[]>([]);
  const [verificationDetail, setVerificationDetail] = useState<VerificationDetail | null>(null);
  const [verificationLeave, setVerificationLeave] = useState({ employee_code: "", start_date: "", end_date: "" });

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
    api<DocumentRecord[]>("/documents?status=pending")
      .then(setDocuments)
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  useEffect(() => {
    if (!user || tab !== "verification") return;
    api<VerificationRecord[]>("/verification-items")
      .then(setVerificationItems)
      .catch((cause: unknown) => setError(message(cause)));
  }, [api, tab, user]);

  async function resolveVerification(itemId: string, status: "resolved" | "rejected", createLeaveRequest = false, cancelLeaveRequest = false) {
    try {
      await api(`/verification-items/${itemId}`, {
        method: "PATCH",
        body: JSON.stringify({ status, create_leave_request: createLeaveRequest,
          cancel_leave_request: cancelLeaveRequest,
          ...(createLeaveRequest || cancelLeaveRequest ? verificationLeave : {}) }),
      });
      setVerificationItems((items) => items.filter((item) => item.id !== itemId));
      setVerificationDetail(null);
      setVerificationLeave({ employee_code: "", start_date: "", end_date: "" });
      setNotice(createLeaveRequest ? "Đã xác minh email và tạo đơn nghỉ đã duyệt, đồng thời cập nhật số dư phép." : cancelLeaveRequest ? "Đã hủy đơn nghỉ khớp email và hoàn số dư phép." : status === "resolved" ? "Đã đánh dấu email đã được HR xác minh." : "Đã đánh dấu email không hợp lệ.");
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
      }) });
      setNewUsername(""); setNewPassword(""); setNewEmployeeId("");
      setNotice("Đã tạo tài khoản."); await loadDashboard();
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
      {["ceo", "deputy_director"].includes(user.role ?? "") && <button className={tab === "documents" ? "nav active" : "nav"} onClick={() => setTab("documents")}>▤ <span>Duyệt tài liệu</span></button>}
      {["superadmin", "hr"].includes(user.role ?? "") && <button className={tab === "verification" ? "nav active" : "nav"} onClick={() => setTab("verification")}>✉ <span>Xác minh email</span></button>}
      <div className="sidebar-foot"><span className="avatar">{user.username.slice(0, 1).toUpperCase()}</span><div className="user-meta"><strong>{user.username}</strong><small>{user.role ?? "Quản trị"}</small></div><button className="icon-button" title="Đăng xuất" onClick={logout}>↗</button></div>
    </aside>
    <main className="main">
      <header className="topbar"><div><p className="eyebrow">HR CORE / LOCAL DASHBOARD</p><h1>{tab === "employees" ? "Hồ sơ nhân viên" : tab === "access" ? "Vai trò & quyền" : tab === "documents" ? "Duyệt tài liệu" : tab === "verification" ? "Xác minh email" : "Phòng ban"}</h1></div><div className="topbar-right"><span className="local-pill"><i /> Chạy cục bộ</span><span className="today">{new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium" }).format(new Date())}</span></div></header>
      {(error || notice) && <div className={error ? "flash error" : "flash success"}>{error || notice}<button onClick={() => { setError(""); setNotice(""); }}>×</button></div>}
      {tab === "employees" && <section>
        <div className="stats-row"><article className="stat-card"><span>Tổng nhân viên</span><strong>{employeeTotal}</strong><small>Hồ sơ trong hệ thống</small></article><article className="stat-card"><span>Đang làm việc</span><strong>{employees.filter((e) => e.status === "active").length}</strong><small>Trong trang hiện tại</small></article><article className="stat-card"><span>Phòng ban</span><strong>{departments.length}</strong><small>Đơn vị đã thiết lập</small></article></div>
        <div className="panel"><div className="panel-head"><div><h2>Danh sách nhân viên</h2><p className="muted">Tìm kiếm và cập nhật hồ sơ nhân sự</p></div>{canWriteEmployees && <button className="primary" onClick={() => { setEditingId(null); setEmployeeForm(emptyEmployee); setShowEmployeeForm(true); }}>＋ Thêm nhân viên</button>}</div>
          <div className="filters"><input placeholder="Tìm theo tên, mã nhân viên…" value={search} onChange={(e) => { setSearch(e.target.value); setEmployeePage(1); }} /><select aria-label="Lọc phòng ban" value={departmentFilter} onChange={(e) => { setDepartmentFilter(e.target.value); setEmployeePage(1); }}><option value="">Tất cả phòng ban</option>{departments.map((department) => <option key={department.id} value={department.id}>{department.name}</option>)}</select><select aria-label="Lọc trạng thái" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setEmployeePage(1); }}><option value="">Mọi trạng thái</option><option value="active">Đang làm việc</option><option value="on_leave">Đang nghỉ</option><option value="terminated">Đã nghỉ việc</option></select><span>{employeeTotal} kết quả</span></div>
          <div className="table-wrap"><table><thead><tr><th>NHÂN VIÊN</th><th>PHÒNG BAN</th><th>CHỨC DANH</th><th>NGÀY VÀO LÀM</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>
            {employees.map((employee) => <tr key={employee.id}><td><div className="employee-cell"><span className="avatar pale">{employee.full_name.slice(0, 1).toUpperCase()}</span><div><strong>{employee.full_name}</strong><small>{employee.employee_code} · {employee.work_email ?? "Chưa có email"}</small></div></div></td><td>{departments.find((d) => d.id === employee.department_id)?.name ?? "—"}</td><td>{employee.position ?? "—"}</td><td>{formatDate(employee.hire_date)}</td><td><span className={`status ${employee.status}`}>{statusLabel(employee.status)}</span></td><td className="actions"><button onClick={() => openEmployeeDetails(employee)}>Chi tiết</button>{canWriteEmployees && <><button onClick={() => editEmployee(employee)}>Sửa</button>{employee.status !== "terminated" && <button className="danger-link" onClick={() => terminateEmployee(employee)}>Nghỉ việc</button>}</>}</td></tr>)}
            {!employees.length && <tr><td colSpan={6} className="empty">Chưa có hồ sơ phù hợp.</td></tr>}
          </tbody></table></div>
          <div className="pagination"><span>Trang {employeePage} / {employeePageCount}</span><div><button className="secondary" disabled={employeePage <= 1} onClick={() => setEmployeePage((page) => Math.max(1, page - 1))}>Trước</button><button className="secondary" disabled={employeePage >= employeePageCount} onClick={() => setEmployeePage((page) => Math.min(employeePageCount, page + 1))}>Tiếp</button></div></div>
        </div>
      </section>}
      {tab === "access" && user.role === "superadmin" && <section className="access-grid">
        <div className="panel"><div className="panel-head"><div><h2>Tài khoản</h2><p className="muted">Gán một vai trò chính cho mỗi tài khoản</p></div></div>
          <form className="user-create" onSubmit={addUser}><input placeholder="Tên đăng nhập" value={newUsername} onChange={(e) => setNewUsername(e.target.value)} minLength={3} required /><input type="password" placeholder="Mật khẩu (tối thiểu 12 ký tự)" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} minLength={12} required /><select value={newRoleId} onChange={(e) => setNewRoleId(e.target.value)}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select><select value={newEmployeeId} onChange={(e) => setNewEmployeeId(e.target.value)}><option value="">Tài khoản kỹ thuật</option>{employees.map((e) => <option key={e.id} value={e.id}>{e.employee_code} · {e.full_name}</option>)}</select><button className="primary">Tạo tài khoản</button></form>
          <div className="table-wrap"><table><thead><tr><th>TÀI KHOẢN</th><th>VAI TRÒ</th><th>TRẠNG THÁI</th><th></th></tr></thead><tbody>{users.map((item) => <tr key={item.id}><td><strong>{item.dashboard_username ?? "Telegram user"}</strong></td><td><select value={item.role_id ?? ""} onChange={(e) => changeUserRole(item, e.target.value)}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></td><td><span className={`status ${item.is_active ? "active" : "terminated"}`}>{item.is_active ? "Hoạt động" : "Đã khóa"}</span></td><td><button className="danger-link" onClick={() => changeUserActive(item)}>{item.is_active ? "Khóa" : "Mở khóa"}</button></td></tr>)}</tbody></table></div>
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
          <button className="secondary" onClick={() => api<DocumentRecord[]>("/documents?status=pending").then(setDocuments).catch((cause: unknown) => setError(message(cause)))}>Làm mới</button>
        </div>
        {documentPreview && <div className="history-panel"><div className="panel-head"><h3>{documentPreview.title}</h3><button className="secondary" onClick={() => setDocumentPreview(null)}>Đóng</button></div><pre className="document-preview">{documentPreview.content}</pre></div>}
        <div className="table-wrap"><table><thead><tr><th>TÀI LIỆU</th><th>NGUỒN</th><th>NGÀY TẢI</th><th>HIỆU LỰC</th><th>THAO TÁC</th></tr></thead>
          <tbody>{documents.map((document) => <tr key={document.id}>
            <td><strong>{document.title}</strong><small>{[document.document_no, document.version].filter(Boolean).join(" · ")}</small></td>
            <td>{document.source_name}</td><td>{formatDate(document.created_at)}</td>
            <td>{formatDate(document.effective_from)} – {formatDate(document.effective_to)}</td>
            <td className="actions"><button onClick={() => api<{ title: string; content: string }>(`/documents/${document.id}`).then(setDocumentPreview).catch((cause: unknown) => setError(message(cause)))}>Xem</button><button onClick={() => reviewDocument(document.id, "active")}>Duyệt</button><button className="danger-link" onClick={() => reviewDocument(document.id, "disputed")}>Cần xem</button></td>
          </tr>)}{!documents.length && <tr><td colSpan={5} className="empty">Không có tài liệu chờ duyệt.</td></tr>}</tbody>
        </table></div>
      </section>}
      {tab === "verification" && <section className="panel">
        <div className="panel-head"><div><h2>Email cần xác minh</h2><p className="muted">Email không đáp ứng điều kiện tự động sẽ chờ HR đối chiếu. HR xác nhận nội dung và dữ liệu nghỉ trước khi tạo đơn.</p></div></div>
        {verificationDetail && <div className="history-panel"><div className="panel-head"><div><h3>{verificationDetail.subject}</h3><p className="muted">{verificationDetail.from_address} · {formatDate(verificationDetail.received_at)}</p></div><button className="secondary" onClick={() => setVerificationDetail(null)}>Đóng</button></div><pre className="document-preview">{verificationDetail.body_text}</pre><div className="form-grid"><label>Mã nhân viên<input value={verificationLeave.employee_code} onChange={(e) => setVerificationLeave({ ...verificationLeave, employee_code: e.target.value })} placeholder="VD: NV001" /></label><label>Từ ngày<input type="date" value={verificationLeave.start_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, start_date: e.target.value })} /></label><label>Đến ngày<input type="date" value={verificationLeave.end_date} onChange={(e) => setVerificationLeave({ ...verificationLeave, end_date: e.target.value })} /></label></div><p className="muted">Tạo đơn sẽ duyệt ngay và trừ số dư theo ngày làm việc thứ Hai–Thứ Sáu. Hãy đối chiếu nội dung email trước khi xác nhận.</p><div className="button-row">{!new Set(["LEAVE_CANCELLATION_REQUIRES_HR", "LEAVE_CHANGE_REQUIRES_HR"]).has(verificationDetail.reason_code) && <button className="primary" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date} onClick={() => { if (window.confirm("Xác nhận tạo đơn nghỉ đã duyệt và cập nhật số dư phép cho nhân viên này?")) void resolveVerification(verificationDetail.id, "resolved", true); }}>Xác minh & tạo đơn nghỉ</button>}{verificationDetail.reason_code === "LEAVE_CANCELLATION_REQUIRES_HR" && <button className="danger-link" disabled={!verificationLeave.employee_code || !verificationLeave.start_date || !verificationLeave.end_date} onClick={() => { if (window.confirm("Xác nhận hủy đơn nghỉ khớp chính xác và hoàn số dư phép?")) void resolveVerification(verificationDetail.id, "resolved", false, true); }}>Xác minh & hủy đơn nghỉ</button>}<button className="secondary" onClick={() => resolveVerification(verificationDetail.id, "resolved")}>Đã xác minh, không tạo đơn</button><button className="danger-link" onClick={() => resolveVerification(verificationDetail.id, "rejected")}>Không hợp lệ</button></div></div>}
        <div className="table-wrap"><table><thead><tr><th>TIÊU ĐỀ</th><th>NGƯỜI GỬI</th><th>LÝ DO</th><th>NHẬN LÚC</th><th></th></tr></thead><tbody>{verificationItems.map((item) => <tr key={item.id}><td>{item.subject}</td><td>{item.from_address}</td><td>{item.reason_code.replaceAll("_", " ").toLowerCase()}</td><td>{formatDate(item.received_at)}</td><td><button onClick={() => api<VerificationDetail>(`/verification-items/${item.id}`).then(setVerificationDetail).catch((cause: unknown) => setError(message(cause)))}>Mở</button></td></tr>)}{!verificationItems.length && <tr><td colSpan={5} className="empty">Không có email chờ xác minh.</td></tr>}</tbody></table></div>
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
