/** 领苗授权数据读取与办理：工作台按模块配置调用这些封装。 */

import { listEntries, runAction } from './backend-service'
import type { EntryRow } from '@/data/types'

export type SeedlingAvailability = {
  苗批编号: string
  苗批数量: number
  已授权数量: number
  已收回数量: number
  已出圃数量: number
  待回报数量: number
  可授权数量: number
  台账一致: boolean
  汇入状态: string
  已被领用: boolean
  已领用片区: string[]
  接收方: {
    授权单号: string
    方案编号: string
    接收片区: string
    status: string
    授权数量: number
    有效数量: number
    实领数量: number
    剩余可领数量: number
    待回报数量: number
    收回数量: number
    领苗流水: EntryRow[]
  }[]
  冲突: string[]
}

export async function loadSeedlingAvailability(batchNo: string): Promise<SeedlingAvailability> {
  const response = await fetch(`/api/seedling-availability/${encodeURIComponent(batchNo)}`)
  if (!response.ok) throw new Error(`苗批 ${batchNo} 暂无法核对`)
  return (await response.json()) as SeedlingAvailability
}

/** 领苗办理统一走通用动作接口，参数随 values 一起提交。 */
export async function claimEntry(
  authorization: EntryRow,
  values: Record<string, string> = {},
): Promise<{ ok: boolean; message: string }> {
  return runAction('seedling_authorization', Number(authorization.id), '开工领用', {
    ...values,
    接收片区: values.接收片区 ?? String(authorization.接收片区 ?? ''),
    方案编号: values.方案编号 ?? String(authorization.方案编号 ?? ''),
  })
}

export async function revokeAuthorization(authorization: EntryRow): Promise<{ ok: boolean; message: string }> {
  return runAction('seedling_authorization', Number(authorization.id), '收回授权')
}

export async function confirmReceipt(
  authorization: EntryRow,
  receiptNo = '',
): Promise<{ ok: boolean; message: string }> {
  return runAction('seedling_authorization', Number(authorization.id), '回报装车', {
    运输回执号: receiptNo,
  })
}

export async function reconcileBatch(batch: EntryRow): Promise<{ ok: boolean; message: string }> {
  return runAction('nursery_batch', Number(batch.id), '核对余量')
}

export { listEntries }
