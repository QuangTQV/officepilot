import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Icon } from "./Icons";

type Api = <T>(path: string, init?: RequestInit) => Promise<T>;
type VehicleType = "motorbike" | "car" | "bicycle" | "other";

export type VehicleRecord = {
  id: string;
  employee_id: string | null;
  employee_code: string | null;
  employee_name: string | null;
  owner_name_masked: string | null;
  license_plate: string;
  license_plate_masked: string;
  color: string | null;
  brand_model: string | null;
  vehicle_type: string;
  monthly_parking_enrolled: boolean;
  is_active: boolean;
  notes: string | null;
};

type EmployeeOption = {
  id: string;
  employee_code: string;
  full_name: string;
};

type VehicleFormState = {
  employee_id: string;
  owner_name: string;
  license_plate: string;
  color: string;
  brand_model: string;
  vehicle_type: VehicleType;
  monthly_parking_enrolled: boolean;
  notes: string;
};

const VEHICLE_TYPES: {
  value: VehicleType;
  label: string;
  rateLabel: string;
  monthlyVnd: number;
}[] = [
  { value: "motorbike", label: "Xe máy", rateLabel: "100.000 đ/tháng", monthlyVnd: 100_000 },
  { value: "car", label: "Ô tô", rateLabel: "1.500.000 đ/tháng", monthlyVnd: 1_500_000 },
  { value: "bicycle", label: "Xe đạp", rateLabel: "Không thu phí", monthlyVnd: 0 },
  { value: "other", label: "Khác", rateLabel: "Tùy chỉnh", monthlyVnd: 0 },
];

const EMPTY_FORM: VehicleFormState = {
  employee_id: "",
  owner_name: "",
  license_plate: "",
  color: "",
  brand_model: "",
  vehicle_type: "motorbike",
  monthly_parking_enrolled: true,
  notes: "",
};

function vehicleTypeInfo(type: string) {
  return VEHICLE_TYPES.find((item) => item.value === type);
}

function vehicleTypeLabel(type: string) {
  return vehicleTypeInfo(type)?.label ?? type;
}

function formatVnd(amount: number) {
  return `${new Intl.NumberFormat("vi-VN").format(amount)} đ`;
}

function errorText(cause: unknown) {
  return cause instanceof Error ? cause.message : "Đã xảy ra lỗi. Vui lòng thử lại.";
}

export function VehiclesPanel({
  api,
  canWrite,
  employees,
  onError,
  onNotice,
}: {
  api: Api;
  canWrite: boolean;
  employees: EmployeeOption[];
  onError: (text: string) => void;
  onNotice: (text: string) => void;
}) {
  const [vehicles, setVehicles] = useState<VehicleRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [vehicleQuery, setVehicleQuery] = useState("");
  const [parkingMonth, setParkingMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [employeeOptions, setEmployeeOptions] = useState<EmployeeOption[]>(employees);

  const [showAddModal, setShowAddModal] = useState(false);
  const [vehicleForm, setVehicleForm] = useState<VehicleFormState>(EMPTY_FORM);
  const [submittingAdd, setSubmittingAdd] = useState(false);
  const [addError, setAddError] = useState("");

  const [deletingVehicle, setDeletingVehicle] = useState<VehicleRecord | null>(null);
  const [submittingDelete, setSubmittingDelete] = useState(false);
  const [deleteError, setDeleteError] = useState("");

  useEffect(() => {
    setEmployeeOptions((current) => (current.length ? current : employees));
  }, [employees]);

  const fetchVehicles = useCallback(
    async (queryText: string) => {
      const trimmed = queryText.trim();
      const params = trimmed ? `?q=${encodeURIComponent(trimmed)}` : "";
      return api<VehicleRecord[]>(`/vehicles${params}`);
    },
    [api],
  );

  useEffect(() => {
    let active = true;
    const trimmed = vehicleQuery.trim();
    const run = () => {
      setLoading(true);
      fetchVehicles(trimmed)
        .then((rows) => {
          if (active) setVehicles(rows);
        })
        .catch((cause: unknown) => {
          if (active) onError(errorText(cause));
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    };

    if (!trimmed) {
      run();
      return () => {
        active = false;
      };
    }

    const timer = window.setTimeout(run, 220);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [fetchVehicles, onError, vehicleQuery]);

  const closeAddModal = useCallback(() => {
    if (submittingAdd) return;
    setShowAddModal(false);
    setAddError("");
    setVehicleForm(EMPTY_FORM);
  }, [submittingAdd]);

  const closeDeleteModal = useCallback(() => {
    if (submittingDelete) return;
    setDeletingVehicle(null);
    setDeleteError("");
  }, [submittingDelete]);

  useEffect(() => {
    if (!showAddModal && !deletingVehicle) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (deletingVehicle) {
        closeDeleteModal();
      } else if (showAddModal) {
        closeAddModal();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [closeAddModal, closeDeleteModal, deletingVehicle, showAddModal]);

  function openAddModal() {
    setVehicleForm(EMPTY_FORM);
    setAddError("");
    setShowAddModal(true);
    if (canWrite) {
      api<{ items: EmployeeOption[] }>("/employees?page=1&page_size=100&status=active")
        .then((result) => {
          if (result.items.length) setEmployeeOptions(result.items);
        })
        .catch(() => undefined);
    }
  }

  function openDeleteModal(vehicle: VehicleRecord) {
    setDeleteError("");
    setDeletingVehicle(vehicle);
  }

  async function handleAddVehicle(event: FormEvent) {
    event.preventDefault();
    setAddError("");
    onError("");
    setSubmittingAdd(true);
    try {
      const created = await api<VehicleRecord>("/vehicles", {
        method: "POST",
        body: JSON.stringify({
          employee_id: vehicleForm.employee_id || null,
          owner_name: vehicleForm.employee_id ? null : vehicleForm.owner_name.trim() || null,
          license_plate: vehicleForm.license_plate.trim(),
          color: vehicleForm.color.trim() || null,
          brand_model: vehicleForm.brand_model.trim() || null,
          vehicle_type: vehicleForm.vehicle_type,
          monthly_parking_enrolled: vehicleForm.monthly_parking_enrolled,
          notes: vehicleForm.notes.trim() || null,
        }),
      });
      setShowAddModal(false);
      setVehicleForm(EMPTY_FORM);
      const updated = await fetchVehicles(vehicleQuery);
      setVehicles(updated);
      onNotice(`Đã thêm xe ${created.license_plate}.`);
    } catch (cause: unknown) {
      setAddError(errorText(cause));
    } finally {
      setSubmittingAdd(false);
    }
  }

  async function confirmDeleteVehicle() {
    if (!deletingVehicle) return;
    setDeleteError("");
    onError("");
    setSubmittingDelete(true);
    const target = deletingVehicle;
    try {
      await api<void>(`/vehicles/${target.id}`, { method: "DELETE" });
      setDeletingVehicle(null);
      setVehicles((current) => current.filter((item) => item.id !== target.id));
      onNotice(`Đã xóa xe ${target.license_plate}.`);
      fetchVehicles(vehicleQuery)
        .then(setVehicles)
        .catch(() => undefined);
    } catch (cause: unknown) {
      setDeleteError(errorText(cause));
    } finally {
      setSubmittingDelete(false);
    }
  }

  const motorbikeCount = vehicles.filter((v) => v.vehicle_type === "motorbike").length;
  const carCount = vehicles.filter((v) => v.vehicle_type === "car").length;
  const monthlyTotalVnd = vehicles.reduce((sum, v) => {
    if (!v.monthly_parking_enrolled) return sum;
    return sum + (vehicleTypeInfo(v.vehicle_type)?.monthlyVnd ?? 0);
  }, 0);

  const selectedType = vehicleTypeInfo(vehicleForm.vehicle_type);
  const colSpan = canWrite ? 6 : 5;

  return (
    <>
      <section className="panel">
        <div className="panel-head vehicles-head">
          <div>
            <h2>Đăng ký vé xe tháng</h2>
            <p className="muted">
              Ba Đình - ICT, tài khoản Indovina 6317889-001. Biển số và chủ xe được mã hóa khi lưu.
            </p>
          </div>
          {canWrite && (
            <div className="vehicles-header-actions">
              <div className="export-control">
                <input
                  type="month"
                  aria-label="Tháng xuất phiếu gửi xe"
                  value={parkingMonth}
                  onChange={(e) => setParkingMonth(e.target.value)}
                />
                <a
                  className="secondary export-link"
                  href={`/api/v1/vehicles/export-monthly?month=${encodeURIComponent(parkingMonth)}`}
                >
                  <Icon name="download" size={15} />
                  <span>Xuất phiếu (.xlsx)</span>
                </a>
              </div>
              <button
                type="button"
                className="primary btn-with-icon"
                onClick={openAddModal}
              >
                <Icon name="plus" size={16} />
                <span>Thêm xe</span>
              </button>
            </div>
          )}
        </div>

        <div className="vehicles-toolbar">
          <label className="vehicles-search">
            <Icon name="search" size={15} />
            <input
              placeholder="Tìm theo tên chủ xe, biển số hoặc hiệu xe..."
              value={vehicleQuery}
              onChange={(e) => setVehicleQuery(e.target.value)}
            />
            {vehicleQuery && (
              <button
                type="button"
                className="vehicles-search-clear"
                aria-label="Xóa từ khóa tìm kiếm"
                onClick={() => setVehicleQuery("")}
              >
                ×
              </button>
            )}
          </label>
          {vehicles.length > 0 && (
            <div className="vehicles-summary" aria-label="Thống kê danh sách xe">
              <span>
                <strong>{vehicles.length}</strong> xe
              </span>
              {motorbikeCount > 0 && (
                <span>
                  <strong>{motorbikeCount}</strong> xe máy
                </span>
              )}
              {carCount > 0 && (
                <span>
                  <strong>{carCount}</strong> ô tô
                </span>
              )}
              {monthlyTotalVnd > 0 && (
                <span className="vehicles-summary-total">
                  {formatVnd(monthlyTotalVnd)}/tháng
                </span>
              )}
            </div>
          )}
        </div>

        <div className="table-wrap vehicles-table-wrap">
          <table>
            <thead>
              <tr>
                <th>CHỦ XE</th>
                <th>BIỂN SỐ</th>
                <th>LOẠI XE</th>
                <th>HIỆU &amp; MÀU XE</th>
                <th>VÉ THÁNG</th>
                {canWrite && <th className="vehicles-actions-col" aria-label="Thao tác"></th>}
              </tr>
            </thead>
            <tbody>
              {vehicles.map((v) => {
                const typeInfo = vehicleTypeInfo(v.vehicle_type);
                const rateText =
                  v.monthly_parking_enrolled && typeInfo && typeInfo.monthlyVnd > 0
                    ? typeInfo.rateLabel
                    : null;
                return (
                  <tr key={v.id}>
                    <td>
                      <div className="vehicle-owner">
                        <strong>{v.employee_name ?? v.employee_code ?? "Chưa gắn chủ xe"}</strong>
                        {v.employee_code && <small className="vehicle-sub">{v.employee_code}</small>}
                        {v.notes && <small className="vehicle-sub vehicle-note">{v.notes}</small>}
                      </div>
                    </td>
                    <td>
                      <div className="vehicle-plate-cell">
                        <span className="plate-badge">{v.license_plate}</span>
                        <small className="vehicle-sub">{v.license_plate_masked}</small>
                      </div>
                    </td>
                    <td>
                      <div className="vehicle-type-cell">
                        <span>{vehicleTypeLabel(v.vehicle_type)}</span>
                        {rateText && <small className="vehicle-sub">{rateText}</small>}
                      </div>
                    </td>
                    <td>{[v.brand_model, v.color].filter(Boolean).join(", ") || "—"}</td>
                    <td>
                      <span
                        className={
                          v.monthly_parking_enrolled ? "vehicle-enroll active" : "vehicle-enroll"
                        }
                      >
                        {v.monthly_parking_enrolled ? "Đã đăng ký" : "Không"}
                      </span>
                    </td>
                    {canWrite && (
                      <td className="actions">
                        <button
                          type="button"
                          className="vehicle-delete-btn"
                          aria-label={`Xóa xe ${v.license_plate}`}
                          onClick={() => openDeleteModal(v)}
                        >
                          <Icon name="trash" size={14} />
                          <span>Xóa</span>
                        </button>
                      </td>
                    )}
                  </tr>
                );
              })}
              {!vehicles.length && (
                <tr>
                  <td colSpan={colSpan} className="empty">
                    <div className="vehicles-empty">
                      {loading ? (
                        <p>Đang tải danh sách xe…</p>
                      ) : vehicleQuery.trim() ? (
                        <>
                          <p>Không tìm thấy xe nào khớp với “{vehicleQuery.trim()}”.</p>
                          <button
                            type="button"
                            className="secondary"
                            onClick={() => setVehicleQuery("")}
                          >
                            Xóa bộ lọc
                          </button>
                        </>
                      ) : (
                        <>
                          <p>Chưa có xe nào trong danh sách vé tháng.</p>
                          {canWrite && (
                            <button
                              type="button"
                              className="primary btn-with-icon"
                              onClick={openAddModal}
                            >
                              <Icon name="plus" size={15} />
                              <span>Thêm xe đầu tiên</span>
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {showAddModal && (
        <div
          className="modal-backdrop"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) closeAddModal();
          }}
        >
          <form
            className="modal vehicle-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="add-vehicle-title"
            onSubmit={handleAddVehicle}
          >
            <div className="modal-head">
              <div>
                <h2 id="add-vehicle-title">Thêm xe mới</h2>
                <p className="muted">Thông tin biển số và chủ xe được mã hóa trước khi lưu.</p>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="Đóng"
                onClick={closeAddModal}
                disabled={submittingAdd}
              >
                ×
              </button>
            </div>

            {addError && (
              <div className="modal-error" role="alert">
                {addError}
              </div>
            )}

            <div className="vehicle-type-field">
              <span className="vehicle-field-label" id="vehicle-type-label">
                Loại xe
              </span>
              <div
                className="vehicle-type-group"
                role="radiogroup"
                aria-labelledby="vehicle-type-label"
              >
                {VEHICLE_TYPES.map((option) => {
                  const selected = vehicleForm.vehicle_type === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      className={selected ? "vehicle-type-pill selected" : "vehicle-type-pill"}
                      onClick={() =>
                        setVehicleForm((current) => ({ ...current, vehicle_type: option.value }))
                      }
                    >
                      <strong>{option.label}</strong>
                      <small>{option.rateLabel}</small>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="form-grid vehicle-form-grid">
              <label>
                Biển kiểm soát
                <input
                  className="plate-input"
                  value={vehicleForm.license_plate}
                  onChange={(e) =>
                    setVehicleForm((current) => ({ ...current, license_plate: e.target.value }))
                  }
                  placeholder="29A-123.45"
                  minLength={4}
                  maxLength={40}
                  autoFocus
                  required
                />
              </label>
              <label>
                Hiệu xe
                <input
                  value={vehicleForm.brand_model}
                  onChange={(e) =>
                    setVehicleForm((current) => ({ ...current, brand_model: e.target.value }))
                  }
                  placeholder="Airblade, Vision, Ford..."
                  maxLength={120}
                />
              </label>
              <label>
                Nhân viên (tùy chọn)
                <select
                  value={vehicleForm.employee_id}
                  onChange={(e) =>
                    setVehicleForm((current) => ({
                      ...current,
                      employee_id: e.target.value,
                      owner_name: e.target.value ? "" : current.owner_name,
                    }))
                  }
                >
                  <option value="">Chưa gắn hồ sơ</option>
                  {employeeOptions.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.employee_code} — {emp.full_name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Chủ xe (nếu chưa gắn)
                <input
                  value={vehicleForm.owner_name}
                  disabled={Boolean(vehicleForm.employee_id)}
                  onChange={(e) =>
                    setVehicleForm((current) => ({ ...current, owner_name: e.target.value }))
                  }
                  placeholder={
                    vehicleForm.employee_id
                      ? "Tự lấy theo hồ sơ nhân viên"
                      : "Nguyễn Văn A"
                  }
                  maxLength={240}
                />
              </label>
              <label>
                Màu xe
                <input
                  value={vehicleForm.color}
                  onChange={(e) =>
                    setVehicleForm((current) => ({ ...current, color: e.target.value }))
                  }
                  placeholder="Đen, Trắng..."
                  maxLength={60}
                />
              </label>
              <label>
                Ghi chú (tùy chọn)
                <input
                  value={vehicleForm.notes}
                  onChange={(e) =>
                    setVehicleForm((current) => ({ ...current, notes: e.target.value }))
                  }
                  placeholder="Tầng hầm B1, thẻ gửi xe..."
                />
              </label>
              <label className="wide-field vehicle-enroll-check">
                <input
                  type="checkbox"
                  checked={vehicleForm.monthly_parking_enrolled}
                  onChange={(e) =>
                    setVehicleForm((current) => ({
                      ...current,
                      monthly_parking_enrolled: e.target.checked,
                    }))
                  }
                />
                <span>
                  Đăng ký vé gửi xe tháng
                  {vehicleForm.monthly_parking_enrolled &&
                    selectedType &&
                    selectedType.monthlyVnd > 0 && (
                      <small className="vehicle-enroll-rate">
                        ({selectedType.rateLabel})
                      </small>
                    )}
                </span>
              </label>
            </div>

            <div className="modal-actions">
              <button
                type="button"
                className="secondary"
                onClick={closeAddModal}
                disabled={submittingAdd}
              >
                Hủy
              </button>
              <button
                type="submit"
                className="primary"
                disabled={submittingAdd || vehicleForm.license_plate.trim().length < 4}
              >
                {submittingAdd ? "Đang thêm…" : "Thêm xe"}
              </button>
            </div>
          </form>
        </div>
      )}

      {deletingVehicle && (
        <div
          className="modal-backdrop"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) closeDeleteModal();
          }}
        >
          <div
            className="modal vehicle-confirm-modal"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-vehicle-title"
          >
            <div className="modal-head">
              <h2 id="delete-vehicle-title">Xóa xe khỏi danh sách?</h2>
              <button
                type="button"
                className="icon-button"
                aria-label="Đóng"
                onClick={closeDeleteModal}
                disabled={submittingDelete}
              >
                ×
              </button>
            </div>

            <div className="vehicle-delete-preview">
              <span className="plate-badge">{deletingVehicle.license_plate}</span>
              <div className="vehicle-delete-meta">
                <strong>
                  {deletingVehicle.employee_name ??
                    deletingVehicle.employee_code ??
                    "Chưa gắn chủ xe"}
                </strong>
                <small>
                  {[
                    vehicleTypeLabel(deletingVehicle.vehicle_type),
                    deletingVehicle.brand_model,
                    deletingVehicle.color,
                  ]
                    .filter(Boolean)
                    .join(", ")}
                </small>
              </div>
            </div>

            <p className="muted vehicle-delete-note">
              Xe sẽ bị gỡ khỏi danh sách đăng ký vé tháng. Bạn có thể đăng ký lại biển số này sau
              nếu cần.
            </p>

            {deleteError && (
              <div className="modal-error" role="alert">
                {deleteError}
              </div>
            )}

            <div className="modal-actions">
              <button
                type="button"
                className="secondary"
                onClick={closeDeleteModal}
                disabled={submittingDelete}
              >
                Hủy
              </button>
              <button
                type="button"
                className="danger-button"
                onClick={() => void confirmDeleteVehicle()}
                disabled={submittingDelete}
              >
                {submittingDelete ? "Đang xóa…" : "Xóa xe"}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
