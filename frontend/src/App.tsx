import type { ReactNode } from "react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import type {
  Case, CaseDirectoryEntry, Member, PriorityId, Project, ProjectDocuments, StatusId, Task,
} from "./types"
import { boardTasks, canManageAs } from "./types"
import type { ThemeId } from "./themes"
import { loadTheme, saveTheme } from "./themes"
import type { AuthStatus, NewCase, SubtaskSuggestion } from "./api"
import * as api from "./api"
import {
  getAuthStatus, getMembers, logout, updateMyEmail, updateMyRole,
} from "./api"
import { NewDocumentModal } from "./components/AddDocumentModal"
import { AddMemberModal } from "./components/AddMemberModal"
import { AddProjectModal } from "./components/AddProjectModal"
import type { BreakdownSource } from "./components/AiBreakdownModal"
import { AiBreakdownModal } from "./components/AiBreakdownModal"
import type { SourceFileLookup, TaskDraft } from "./components/Board"
import { Board } from "./components/Board"
import type { DashboardTab } from "./components/Dashboard"
import { Dashboard } from "./components/Dashboard"
import { DocumentFileModal } from "./components/DocumentFileModal"
import { RequestDocumentModal } from "./components/RequestDocumentModal"
import { DocumentPanel, DocumentsView } from "./components/Documents"
import { LoginScreen } from "./components/LoginScreen"
import { RightSidebar } from "./components/RightSidebar"
import { Sidebar } from "./components/Sidebar"
import { Topbar } from "./components/Topbar"
import { IconClose, IconGithub, IconSparkle } from "./components/Icons"
import "./App.css"

/** ต่ำกว่าความกว้างนี้แถบซ้ายลอยทับบอร์ดแทนการกินพื้นที่ — ต้องตรงกับ @media ใน App.css */
const NARROW_SIDEBAR = 900

/** กลับมาที่แท็บถี่ ๆ ไม่ต้องโหลดใหม่ทุกครั้ง — สลับไปมาภายในเวลานี้ใช้ข้อมูลเดิม */
const REFRESH_ON_RETURN_MS = 5_000

export type Filters = { assigneeId: string | null; priority: PriorityId | null }

export default function App() {
  const [projects, setProjects] = useState<Project[]>([])
  const [syncError, setSyncError] = useState<string | null>(null)
  /** โหลดข้อมูลไม่สำเร็จ — แยกจาก syncError (บันทึกไม่สำเร็จ) เพราะข้อความและทางแก้ต่างกัน */
  const [loadError, setLoadError] = useState<string | null>(null)
  const [allMembers, setAllMembers] = useState<Member[]>([])
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null)
  const [memberModalOpen, setMemberModalOpen] = useState(false)
  const [projectModalOpen, setProjectModalOpen] = useState(false)
  const [query, setQuery] = useState("")
  const [filters, setFilters] = useState<Filters>({ assigneeId: null, priority: null })
  // จอแคบเริ่มแบบพับไว้ — แถบซ้ายจะลอยทับบอร์ด เปิดเองเมื่ออยากใช้
  const [collapsed, setCollapsed] = useState(() => window.innerWidth <= NARROW_SIDEBAR)
  /** แผงขวาแบบลิ้นชัก — ใช้เฉพาะจอแคบที่แผงขวาถูกซ่อน */
  const [panelOpen, setPanelOpen] = useState(false)
  // แตะรายการในแถบซ้ายที่ลอยอยู่แล้วให้แถบหุบเอง ไม่งั้นบังบอร์ดที่เพิ่งเลือก
  const closeSidebarIfNarrow = () => {
    if (window.innerWidth <= NARROW_SIDEBAR) setCollapsed(true)
  }
  const [groupBy, setGroupBy] = useState<"status" | "category">("status")
  const [aiOpen, setAiOpen] = useState(false)
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null)
  const [selectedMemberId, setSelectedMemberId] = useState<string | null>(null)
  const [dashTab, setDashTab] = useState<DashboardTab | null>(null)
  const [starredIds, setStarredIds] = useState<string[]>([])
  const [theme, setTheme] = useState<ThemeId>(loadTheme)
  const [auth, setAuth] = useState<AuthStatus | null>(null)

  // ---- หน้า Documents ----
  /** "board" = บอร์ดโปรเจค (เดิม) · "documents" = หน้าเรื่อง/เอกสาร */
  const [view, setView] = useState<"board" | "documents">("board")
  const [cases, setCases] = useState<Case[]>([])
  const [directory, setDirectory] = useState<CaseDirectoryEntry[]>([])
  /** เอกสารของโปรเจคที่เปิดอยู่ — โหลดใหม่เมื่อสลับโปรเจคหรือมีการเปลี่ยนแปลงในหน้า Documents */
  const [projectDocs, setProjectDocs] = useState<{ projectId: string; data: ProjectDocuments } | null>(null)
  const [casesVersion, setCasesVersion] = useState(0)
  /** modal ส่ง/ขอเอกสารจากบอร์ด — ผูกโปรเจคที่เปิดอยู่ให้เลย */
  const [boardDocOpen, setBoardDocOpen] = useState(false)
  const [boardReqOpen, setBoardReqOpen] = useState(false)
  const [activeCaseId, setActiveCaseId] = useState<string | null>(null)
  const [docModalOpen, setDocModalOpen] = useState(false)
  /** id ของเรื่องที่กำลังจัดการสมาชิกอยู่ — null = ปิด */
  const [caseMemberModalId, setCaseMemberModalId] = useState<string | null>(null)
  /** ไฟล์ที่กำลังให้ AI แตกงาน + โปรเจคปลายทาง — null = ปิด */
  const [aiFile, setAiFile] = useState<(BreakdownSource & { projectId: string }) | null>(null)

  const searchRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    saveTheme(theme)
  }, [theme])

  /** โหลดโปรเจคทั้งหมดจาก database */
  const refreshProjects = useCallback(async () => {
    try {
      const rows = await api.getProjects()
      setProjects(rows)
      // ล้างแค่ error ตอนโหลด — ห้ามล้าง syncError ไม่งั้น error ตอนบันทึกจะหายทันที
      // เพราะ sync() เรียกฟังก์ชันนี้ต่อท้ายเสมอ ผู้ใช้เลยไม่เคยเห็นว่าบันทึกไม่สำเร็จ
      setLoadError(null)
      return rows
    } catch (e) {
      if (api.isUnauthorized(e)) {
        // ยังไม่ล็อกอินไม่ใช่ความผิดพลาด — หน้า LoginScreen บอกอยู่แล้ว
        setProjects([])
        setLoadError(null)
      } else {
        // โหลดไม่ได้ไม่เท่ากับไม่มีโปรเจค — เก็บข้อมูลเดิมไว้ แล้วบอกให้ลองใหม่
        setLoadError(e instanceof Error ? e.message : "Cannot reach the API")
      }
      return null
    }
  }, [])

  /**
   * ยิง API แล้วโหลดข้อมูลใหม่ — ถ้าพลาดจะดึงของจริงจาก server กลับมา
   * เพื่อไม่ให้หน้าจอค้างอยู่ที่สถานะที่ไม่ได้บันทึกจริง
   */
  const sync = useCallback(
    async (action: () => Promise<unknown>) => {
      try {
        await action()
        setSyncError(null)
      } catch (e) {
        setSyncError(
          api.isUnauthorized(e) ? null : e instanceof Error ? e.message : "Save failed",
        )
      }
      await refreshProjects()
    },
    [refreshProjects],
  )

  /** รายชื่อพนักงานมาจาก database — ถ้าต่อ API ไม่ได้ค่อยใช้ข้อมูลตัวอย่างในเครื่อง */
  const refreshMembers = useCallback(async () => {
    try {
      const rows = await getMembers()
      setAllMembers(
        rows.map(({ id, name, role, color, avatarUrl }) => ({
          id, name, role, color, avatarUrl,
        })),
      )
    } catch {
      // ยังไม่ได้ล็อกอินหรือ backend ยังไม่ขึ้น — ไม่มีรายชื่อให้แสดง
      setAllMembers([])
    }
  }, [])

  const refreshCases = useCallback(async () => {
    try {
      const [mine, all] = await Promise.all([api.getCases(), api.getCaseDirectory()])
      setCases(mine)
      setDirectory(all)
      setCasesVersion((v) => v + 1)
    } catch {
      // ยังไม่ล็อกอิน — หน้า LoginScreen บอกอยู่แล้ว
      setCases([])
    }
  }, [])

  const refreshAuth = useCallback(async () => {
    try {
      setAuth(await getAuthStatus())
    } catch {
      // backend ยังไม่ขึ้น — ถือว่ายังไม่ได้ล็อกอิน
      setAuth({ configured: false, signupOpen: false, member: null })
    }
  }, [])

  useEffect(() => {
    // ถามสถานะล็อกอิน + รายชื่อพนักงานตอนเปิดหน้า — sync กับ backend ไม่ใช่ derived state
    // oxlint-disable-next-line react/set-state-in-effect
    void refreshAuth()
    // oxlint-disable-next-line react/set-state-in-effect
    void refreshMembers()
    // oxlint-disable-next-line react/set-state-in-effect
    void refreshProjects()
    // oxlint-disable-next-line react/set-state-in-effect
    void refreshCases()
  }, [refreshAuth, refreshMembers, refreshProjects, refreshCases])

  // บอร์ดไม่ได้อัปเดตแบบเรียลไทม์ — โหลดใหม่ตอนผู้ใช้กลับมาที่แท็บนี้แทน
  // เช่น ไป merge PR บน GitHub แล้วสลับกลับมา จะเห็นการ์ดที่ webhook ย้ายให้โดยไม่ต้องกด F5
  // focus กับ visibilitychange มักยิงคู่กัน — เว้นระยะไว้ จะได้ไม่โหลดซ้ำสองรอบติดกัน
  const signedIn = auth?.member != null
  useEffect(() => {
    if (!signedIn) return
    let last = Date.now()
    const onReturn = () => {
      if (document.visibilityState !== "visible" || Date.now() - last < REFRESH_ON_RETURN_MS) return
      last = Date.now()
      void refreshProjects()
      void refreshCases()
    }
    window.addEventListener("focus", onReturn)
    document.addEventListener("visibilitychange", onReturn)
    return () => {
      window.removeEventListener("focus", onReturn)
      document.removeEventListener("visibilitychange", onReturn)
    }
  }, [signedIn, refreshProjects, refreshCases])

  // null เมื่อยังไม่มีโปรเจคสักใบ — หน้าจอจะแสดง empty state แทน
  const project = projects.find((p) => p.id === activeProjectId) ?? projects[0] ?? null
  const me = auth?.member?.id ?? null
  /** เจ้าของโปรเจคที่เปิดอยู่ — ลบโปรเจคกับตั้ง admin ได้คนเดียว */
  const isOwner = project !== null && me !== null && project.ownerId === me
  /** เจ้าของหรือ admin — เพิ่มงาน มอบหมาย จัดการสมาชิก แตกงานด้วย AI */
  const canManage = canManageAs(project, me)

  const projectMembers = useMemo(
    () => (project ? allMembers.filter((m) => project.memberIds.includes(m.id)) : []),
    [allMembers, project],
  )

  const availableMembers = useMemo(
    () => (project ? allMembers.filter((m) => !project.memberIds.includes(m.id)) : allMembers),
    [allMembers, project],
  )


  const addTask = (status: StatusId, draft: TaskDraft) => {
    if (!project) return
    void sync(() => api.createTask(project.id, { ...draft, status }))
  }

  /**
   * เพิ่มผลลัพธ์จาก AI — สร้างการ์ดแม่จากหัวข้อที่พิมพ์ไว้ 1 ใบ
   * แล้วเก็บงานย่อยไว้ข้างใน (ไม่ขึ้นบนบอร์ด ดูได้จากแผงรายละเอียดฝั่งขวา)
   */
  const addSuggestions = (
    parentTitle: string,
    picked: SubtaskSuggestion[],
    target: { projectId: string; sourceFileId?: string } | null = project && { projectId: project.id },
  ) => {
    if (!target) return
    const totalHours = picked.reduce((sum, s) => sum + s.estimateHours, 0)

    void sync(async () => {
      const parent = await api.createTask(target.projectId, {
        title: parentTitle,
        estimateHours: totalHours || null,
        sourceFileId: target.sourceFileId ?? null,
      })
      // AI อ้างถึงงานที่ต้องเสร็จก่อนด้วย "ตำแหน่งในลิสต์" เพราะตอนนั้นยังไม่มี id
      // สร้างไล่ตามลำดับแล้วเก็บ id ไว้ ตัวที่อ้างถึงจึงถูกสร้างไปแล้วเสมอ (อ้างถอยหลังอย่างเดียว)
      const created: string[] = []
      for (const s of picked) {
        const task = await api.createTask(target.projectId, {
          title: s.title,
          description: s.description || null,
          parentId: parent.id,
          category: s.category,
          tags: s.tags,
          estimateHours: s.estimateHours,
          complexity: s.complexity,
          dependsOn: s.dependsOn.map((i) => created[i]).filter(Boolean),
          sourceFileId: target.sourceFileId ?? null,
          dueDate: s.dueDate || null,
        })
        created.push(task.id)
      }
      setSelectedTaskId(parent.id)
      if (target.sourceFileId) {
        const c = cases.find((x) => x.files.some((f) => f.id === target.sourceFileId))
        const f = c?.files.find((x) => x.id === target.sourceFileId)
        if (c && f && f.status === "received") await api.updateCaseFile(c.id, f.id, { status: "in_progress" })
        await refreshCases()
        setActiveProjectId(target.projectId)
        setView("board")
      }
    })
  }

  /** ลบงานแม่ — งานย่อยถูกลบตามด้วย cascade ที่ฝั่ง database */
  const deleteTask = (taskId: string) => void sync(() => api.deleteTask(taskId))

  /**
   * ใส่คนให้งาน — งานที่ยัง "รอเริ่ม" ย้ายไป "กำลังทำ" ให้เลย
   * งานที่อยู่รอตรวจ/เสร็จแล้วไม่ถูกย้าย เพราะการเพิ่มคนตรงนั้นคือการหาคนมาตรวจ ไม่ใช่เริ่มทำใหม่
   */
  const assignAndStart = async (task: Task, memberId: string) => {
    await api.setAssignee(task.id, memberId, true)
    if (task.status === "todo") {
      await api.updateTask(task.id, { status: "in-progress" })
    }
  }

  const toggleAssignee = (taskId: string, memberId: string) => {
    const task = project?.tasks.find((t) => t.id === taskId)
    if (!task) return
    const adding = !task.assigneeIds.includes(memberId)
    void sync(() => (adding ? assignAndStart(task, memberId) : api.setAssignee(taskId, memberId, false)))
  }

  /** รับงานเอง — ถ้ายังไม่ได้อยู่ในโปรเจคจะถูกเพิ่มเข้าให้ด้วย */
  const claimTask = (taskId: string) => {
    const me = auth?.member
    const task = project?.tasks.find((t) => t.id === taskId)
    if (!me || !project || !task) return
    void sync(() => assignAndStart(task, me.id))
  }

  /**
   * ปิดงานอาจทำให้ไฟล์แนบของการ์ดเข้าที่เก็บเอกสารกลาง — โหลดรายการเอกสารใหม่ด้วย
   * ไม่งั้นหน้า Documents กับแผงเอกสารของโปรเจคจะยังไม่เห็นไฟล์ที่เพิ่งเข้าไป
   */
  const patchTask = (taskId: string, patch: Parameters<typeof api.updateTask>[1]) =>
    void sync(() => api.updateTask(taskId, patch)).then(() => {
      if (patch.status === "complete") void refreshCases()
    })

  const uploadAttachments = (taskId: string, files: File[]) =>
    void sync(() => api.uploadTaskAttachments(taskId, files))

  const removeAttachment = (taskId: string, attachmentId: string) =>
    void sync(() => api.deleteTaskAttachment(taskId, attachmentId))

  /** ตั้งที่เก็บประจำโปรเจค — งานที่ปิดไปแล้วแต่ไฟล์ยังรออยู่จะถูกเก็บทันที จึงโหลดเอกสารใหม่ด้วย */
  const setDocumentSpace = (caseId: string | null) => {
    if (!project) return
    void sync(() => api.updateProject(project.id, { documentCaseId: caseId })).then(() => refreshCases())
  }

  const addExistingMember = (memberId: string) => {
    if (!project) return
    void sync(() => api.addProjectMember(project.id, memberId))
  }

  /** เอาออกจากโปรเจค — backend ถอด assign ในโปรเจคนี้ให้ด้วย */
  const removeMember = (memberId: string) => {
    if (!project) return
    void sync(() => api.removeProjectMember(project.id, memberId))
  }

  // ---------- โปรเจค ----------

  const addProject = (name: string, githubRepo: string | null = null, memberIds: string[] = []) => {
    void sync(async () => {
      const created = await api.createProject(name, githubRepo)
      for (const memberId of memberIds) {
        await api.addProjectMember(created.id, memberId)
      }
      setActiveProjectId(created.id)
    })
  }

  const renameProject = (name: string) => {
    if (!project) return
    void sync(() => api.updateProject(project.id, { name }))
  }

  const deleteProject = () => {
    if (!project) return
    const rest = projects.filter((p) => p.id !== project.id)
    setStarredIds((prev) => prev.filter((id) => id !== project.id))
    setActiveProjectId(rest[0]?.id ?? null)
    setSelectedTaskId(null)
    void sync(() => api.deleteProject(project.id))
  }

  // ---- Documents ----
  // ต่างจาก sync() ของบอร์ด: โยน error ต่อให้ modal โชว์เอง เพราะการอัปโหลดมีสาเหตุพลาดหลายแบบ
  // (ไฟล์ใหญ่ ชนิดไม่รับ โปรเจคถูกผูกแล้ว) ที่ผู้ใช้ต้องเห็นตรงจุดที่กด
  const createCase = async (input: NewCase) => {
    const created = await api.createCase(input)
    await refreshCases()
    setActiveCaseId(created.id)
  }

  /** เรียก API ของหน้า Documents แล้วโหลดที่เก็บใหม่ */
  const thenRefresh = <A extends unknown[]>(call: (...args: A) => Promise<unknown>) =>
    async (...args: A) => {
      await call(...args)
      await refreshCases()
    }

  const caseActions = {
    onUpdate: thenRefresh(api.updateCase),
    onDelete: async (id: string) => {
      await api.deleteCase(id)
      setActiveCaseId(null)
      await refreshCases()
    },
    onAddFile: thenRefresh(api.addCaseFile),
    onUpdateFile: thenRefresh(api.updateCaseFile),
    onDeleteFile: thenRefresh(api.deleteCaseFile),
    onManageMembers: (id: string) => { setCaseMemberModalId(id); void refreshMembers() },
    onBreakdown: (c: Case, file: Case["files"][number]) => {
      if (!file.projectId) return
      setAiFile({ caseId: c.id, fileId: file.id, filename: file.filename, caseTitle: file.title, projectId: file.projectId })
    },
    onRequest: thenRefresh(api.createDocumentRequest),
    onFulfill: thenRefresh(api.fulfillDocumentRequest),
    onFulfillUpload: async (id: string, requestId: string, input: api.NewCaseFile) => {
      const before = new Set(cases.find((c) => c.id === id)?.files.map((f) => f.id) ?? [])
      const updated = await api.addCaseFile(id, input)
      const added = updated.files.find((f) => !before.has(f.id))
      if (added) await api.fulfillDocumentRequest(id, requestId, added.id)
      await refreshCases()
    },
    onDecline: thenRefresh(api.declineDocumentRequest),
    onCancelRequest: thenRefresh(api.cancelDocumentRequest),
  }

  /** ที่เก็บที่มีเอกสารของโปรเจคที่เปิดอยู่แล้ว — ตั้งเป็นค่าเริ่มต้นตอนส่งเอกสารจากบอร์ด */
  const shownProjectId = project?.id ?? null
  useEffect(() => {
    if (!shownProjectId) return
    let alive = true
    api.getProjectDocuments(shownProjectId)
      .then((data) => { if (alive) setProjectDocs({ projectId: shownProjectId, data }) })
      .catch(() => { if (alive) setProjectDocs({ projectId: shownProjectId, data: { files: [], requests: [] } }) })
    return () => { alive = false }
  }, [shownProjectId, casesVersion])
  const shownDocs = projectDocs && projectDocs.projectId === shownProjectId ? projectDocs.data : null

  const boardDefaultSpace = project
    ? cases.find((c) => c.files.some((f) => f.projectId === project.id))?.id
    : undefined

  const activeCaseView = cases.find((c) => c.id === activeCaseId) ?? null

  /** ชื่อไฟล์ต้นทางของงานทุกใบ — ทำครั้งเดียวจากทุกเรื่องที่เห็น การ์ดจะได้ไม่ต้องค้นเอง */
  const sourceFiles: SourceFileLookup = new Map(
    cases.flatMap((c) => c.files.map((f) => [f.id, { name: f.filename, url: api.caseFileUrl(c.id, f.id) }] as const)),
  )

  const activeCase = cases.find((c) => c.id === caseMemberModalId) ?? null
  const caseMembers = activeCase ? allMembers.filter((m) => activeCase.memberIds.includes(m.id)) : []
  const caseAvailable = activeCase ? allMembers.filter((m) => !activeCase.memberIds.includes(m.id)) : []
  const caseIsOwner = activeCase !== null && me !== null && activeCase.ownerId === me


  const toggleStar = () => {
    if (!project) return
    setStarredIds((prev) =>
      prev.includes(project.id) ? prev.filter((id) => id !== project.id) : [...prev, project.id],
    )
  }

  return (
    <div className="app">
      {syncError && (
        <div className="sync-error" role="alert">
          Could not save your change: {syncError}
          <button type="button" className="sync-error-close" aria-label="Dismiss" onClick={() => setSyncError(null)}>
            <IconClose size={14} />
          </button>
        </div>
      )}
      {loadError && projects.length > 0 && (
        <div className="sync-error" role="alert">
          Could not load the latest data: {loadError}
          <button type="button" className="sync-error-retry" onClick={() => void refreshProjects()}>Retry</button>
        </div>
      )}
      {!collapsed && (
        <Sidebar
          projects={projects}
          activeProjectId={project?.id ?? null}
          starredIds={starredIds}
          currentMemberId={auth?.member?.id ?? null}
          members={projectMembers}
          filters={filters}
          onChangeFilters={setFilters}
          onSelectProject={(id) => { setActiveProjectId(id); setView("board"); closeSidebarIfNarrow() }}
          onOpenAddProject={() => setProjectModalOpen(true)}
          onCollapse={() => setCollapsed(true)}
          cases={cases}
          activeCaseId={view === "documents" ? activeCaseId : null}
          documentsOpen={view === "documents"}
          onOpenDocuments={() => { setView("documents"); setActiveCaseId(null); closeSidebarIfNarrow() }}
          onSelectCase={(id) => { setView("documents"); setActiveCaseId(id); closeSidebarIfNarrow() }}
          onOpenAddDocument={() => { setView("documents"); setDocModalOpen(true) }}
        />
      )}

      <main className="main">
        <Topbar
          documents={view === "documents"}
          documentName={view === "documents" ? activeCaseView?.title ?? null : null}
          project={project}
          projects={projects}
          taskCount={project ? boardTasks(project.tasks).length : 0}
          query={query}
          searchRef={searchRef}
          starred={project ? starredIds.includes(project.id) : false}
          collapsed={collapsed}
          theme={theme}
          canDelete={isOwner}
          groupBy={groupBy}
          auth={auth}
          onChangeGroupBy={setGroupBy}
          onQueryChange={setQuery}
          onSelectProject={setActiveProjectId}
          onRenameProject={renameProject}
          onDeleteProject={deleteProject}
          onToggleStar={toggleStar}
          onExpand={() => setCollapsed(false)}
          showPanelButton={(view === "board" && project !== null) || (view === "documents" && activeCaseView != null)}
          onTogglePanel={() => setPanelOpen((v) => !v)}
          onChangeTheme={setTheme}
          onLogout={async () => {
            await logout()
            await refreshAuth()
          }}
          onChangeRole={async (role) => {
            await updateMyRole(role)
            await refreshAuth()
          }}
          onChangeEmail={async (email) => {
            await updateMyEmail(email)
            await refreshAuth()
          }}
        />

        {auth !== null && auth.member === null ? (
          <LoginScreen
            githubReady={auth.configured}
            signupOpen={auth.signupOpen}
            onSignedIn={async () => {
              // โหลดทุกอย่างใหม่หลังล็อกอิน — ก่อนหน้านี้ทุก request ได้ 401 จึงว่างหมด
              await refreshAuth()
              await Promise.all([refreshMembers(), refreshProjects(), refreshCases()])
            }}
          />
        ) : view === "documents" ? (
          <DocumentsView
            cases={cases}
            directory={directory}
            projects={projects}
            members={allMembers}
            currentMemberId={me}
            selected={activeCaseView}
            onSelect={setActiveCaseId}
            onNew={() => setDocModalOpen(true)}
            onOpenProject={(id) => { setActiveProjectId(id); setView("board") }}
            {...caseActions}
          />
        ) : project === null && loadError ? (
          <LoadFailed message={loadError} onRetry={() => void refreshProjects()} />
        ) : project === null ? (
          <EmptyProjects onOpen={() => setProjectModalOpen(true)} />
        ) : (
          <Board
            project={project}
            members={projectMembers}
            sourceFiles={sourceFiles}
            query={query}
            filters={filters}
            groupBy={groupBy}
            selectedTaskId={selectedTaskId}
            currentMemberId={auth?.member?.id ?? null}
            onClaimTask={claimTask}
            onOpenTask={(id) => setSelectedTaskId(id || null)}
            onSetSubtaskStatus={(id, status) => patchTask(id, { status })}
            onAddTask={addTask}
            onChangeStatus={(taskId, status) => patchTask(taskId, { status })}
            onToggleAssignee={toggleAssignee}
            onSetPriority={(taskId, priority: PriorityId) => patchTask(taskId, { priority })}
            onSetDue={(taskId, dueDate) => patchTask(taskId, { dueDate })}
            onSetCategory={(taskId, category) => patchTask(taskId, { category })}
            onSetDescription={(taskId, description) => patchTask(taskId, { description })}
            onUploadAttachments={uploadAttachments}
            onRemoveAttachment={removeAttachment}
            onDeleteTask={(id) => {
              deleteTask(id)
              if (id === selectedTaskId) setSelectedTaskId(null)
            }}
            onAddMember={() => { setMemberModalOpen(true); void refreshMembers() }}
            onClearFilters={() => {
              setFilters({ assigneeId: null, priority: null })
              setQuery("")
            }}
            canManage={canManage}
          />
        )}
      </main>

      {view === "documents" && activeCaseView && (
        <SidePanel open={panelOpen} onClose={() => setPanelOpen(false)}>
          <DocumentPanel
            key={activeCaseView.id}
            c={activeCaseView}
            members={allMembers}
            currentMemberId={me}
            onDelete={caseActions.onDelete}
            onManageMembers={caseActions.onManageMembers}
            onClose={() => setActiveCaseId(null)}
          />
        </SidePanel>
      )}

      {view === "board" && (
      <SidePanel open={panelOpen} onClose={() => setPanelOpen(false)}>
        {/* key ตามคนที่ล็อกอิน — แผง GitHub ดึงข้อมูลตอน mount ถ้าไม่ remount หลังล็อกอิน
            จะค้างข้อความ "sign in first" ไปจนกว่าจะถึงรอบ poll ถัดไป (5 นาที) */}
        <RightSidebar
          key={me ?? "anon"}
          project={project}
          members={projectMembers}
          onOpenTaskRef={(ref) => setQuery(ref)}
          onAddMember={() => { setPanelOpen(false); setMemberModalOpen(true); void refreshMembers() }}
          onOpenProject={() => { setPanelOpen(false); setDashTab("project") }}
          onOpenMember={(id) => {
            setPanelOpen(false)
            setSelectedMemberId(id)
            setSelectedTaskId(null)
            setDashTab("member")
          }}
          canManage={canManage}
          docs={shownDocs}
          onAddDocument={() => setBoardDocOpen(true)}
          onRequestDocument={() => setBoardReqOpen(true)}
          onOpenDocument={(id) => { setView("documents"); setActiveCaseId(id) }}
          spaces={cases.map((c) => ({ id: c.id, title: c.title }))}
          onSetDocumentSpace={setDocumentSpace}
        />
      </SidePanel>
      )}

      {canManage && view === "board" && (
        <button
          type="button"
          className="ai-fab"
          title="Break down work with AI"
          aria-label="Break down work with AI"
          onClick={() => setAiOpen(true)}
        >
          <IconSparkle size={22} />
        </button>
      )}

      {aiOpen && project && (
        <AiBreakdownModal
          projectName={project.name}
          onClose={() => setAiOpen(false)}
          onAdd={(t, picked) => addSuggestions(t, picked)}
        />
      )}

      {aiFile && (
        <AiBreakdownModal
          projectName={projects.find((p) => p.id === aiFile.projectId)?.name ?? ""}
          source={aiFile}
          onClose={() => setAiFile(null)}
          onAdd={(t, picked) =>
            addSuggestions(t, picked, { projectId: aiFile.projectId, sourceFileId: aiFile.fileId })
          }
        />
      )}

      {projectModalOpen && (
        <AddProjectModal
          usedRepos={projects.map((p) => p.githubRepo).filter((r): r is string => r !== null)}
          onClose={() => setProjectModalOpen(false)}
          onAdd={addProject}
          onMembersChanged={refreshMembers}
        />
      )}

      {dashTab !== null && project && (
        <Dashboard
          project={project}
          members={projectMembers}
          tab={dashTab}
          memberId={selectedMemberId}
          onChangeTab={setDashTab}
          onSelectMember={setSelectedMemberId}
          onClose={() => setDashTab(null)}
          onOpenTask={(id) => {
            setDashTab(null)
            setSelectedTaskId(id)
          }}
        />
      )}

      {memberModalOpen && project && (
        <AddMemberModal
          linkedSpaces={cases
            .filter((c) => c.files.some((f) => f.projectId === project.id) && canManageAs(c, me))
            .map((c) => ({ id: c.id, title: c.title, memberIds: c.memberIds }))}
          onAddToSpace={(spaceId, memberId) => void api.addCaseMember(spaceId, memberId).then(refreshCases)}
          projectName={project.name}
          githubRepo={project.githubRepo}
          members={projectMembers}
          ownerId={project.ownerId}
          adminIds={project.adminIds}
          isOwner={isOwner}
          available={availableMembers}
          onClose={() => setMemberModalOpen(false)}
          onAddExisting={addExistingMember}
          onRemove={removeMember}
          onSetRole={(id, role) => void sync(() => api.setProjectMemberRole(project.id, id, role))}
          onImported={refreshMembers}
        />
      )}

      {boardDocOpen && project && (
        <DocumentFileModal
          linkable={[project]}
          spaces={cases}
          defaultSpaceId={boardDefaultSpace}
          lockedProject={project}
          onClose={() => setBoardDocOpen(false)}
          onSubmit={(input, spaceId) => caseActions.onAddFile(spaceId, input)}
          onSave={async () => {}}
        />
      )}

      {boardReqOpen && project && (
        <RequestDocumentModal
          directory={directory}
          members={allMembers}
          spaces={cases}
          defaultSpaceId={boardDefaultSpace}
          lockedProject={project}
          onClose={() => setBoardReqOpen(false)}
          onSubmit={(input, spaceId) => caseActions.onRequest(spaceId, input)}
        />
      )}

      {docModalOpen && (
        <NewDocumentModal
          onClose={() => setDocModalOpen(false)}
          onCreate={createCase}
        />
      )}

      {activeCase && (
        <AddMemberModal
          noun="document"
          projectName={activeCase.title}
          githubRepo={null}
          members={caseMembers}
          ownerId={activeCase.ownerId}
          adminIds={activeCase.adminIds}
          isOwner={caseIsOwner}
          available={caseAvailable}
          onClose={() => setCaseMemberModalId(null)}
          onAddExisting={(id) => void api.addCaseMember(activeCase.id, id).then(refreshCases)}
          onRemove={(id) => void api.removeCaseMember(activeCase.id, id).then(refreshCases)}
          onSetRole={(id, role) => void api.setCaseMemberRole(activeCase.id, id, role).then(refreshCases)}
          onImported={refreshMembers}
        />
      )}
    </div>
  )
}

/** กรอบแผงขวา — จอแคบกลายเป็นลิ้นชักที่ปิดได้ จอกว้างแสดงค้างไว้ (ดู .rs-wrap ใน App.css) */
function SidePanel({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  return (
    <div className={"rs-wrap" + (open ? " is-open" : "")}>
      <button type="button" className="rs-close" aria-label="Close side panel" onClick={onClose}>
        <IconClose size={14} />
      </button>
      {children}
    </div>
  )
}

/** โหลดโปรเจคไม่ได้ — ต้องไม่หน้าตาเหมือน "ยังไม่มีโปรเจค" ไม่งั้นผู้ใช้คิดว่างานหายหมด */
function LoadFailed({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="empty-projects" role="alert">
      <h2>Could not load your projects</h2>
      <p>{message}</p>
      <button type="button" className="btn btn-primary" onClick={onRetry}>
        Try again
      </button>
    </div>
  )
}

function EmptyProjects({ onOpen }: { onOpen: () => void }) {
  return (
    <div className="empty-projects">
      <h2>No projects yet</h2>
      <p>Add a GitHub repository as a board, or start from an empty project</p>
      <button type="button" className="btn btn-primary" onClick={onOpen}>
        <IconGithub size={14} /> Add project
      </button>
    </div>
  )
}
