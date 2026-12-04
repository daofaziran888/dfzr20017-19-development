/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type DeliveryCheck = { ok: boolean; detail: string; value: string | null }

export type DeliveryArtifact = {
  产物编号: string
  版本: string
  状态: string
  底本身份: string
  目标格式: string
  分辨率: string
  回执号: string
}

export type DeliveryReceipt = {
  回执号: string
  办理标识: string
  底本身份: string
  目标格式: string
  分辨率: string
  版本: string
  产物编号: string
  状态: string
  审批: string
  签发时间: string
}

export type DeliveryResult = {
  ok: boolean
  message: string
  办理标识: string
  源文件: string
  底本身份: string
  底本状态: string
  交付状态: string
  目标格式?: string | null
  分辨率?: string | null
  已交付产物: string[]
  待复核产物: string[]
  交付回执号: string
  artifacts: DeliveryArtifact[]
  receipts: DeliveryReceipt[]
  checks: Record<string, DeliveryCheck>
  artifact?: DeliveryArtifact | null
  receipt?: DeliveryReceipt | null
  replayed: boolean
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
