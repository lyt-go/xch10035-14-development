<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <div v-if="meta.key === 'seedling_authorization'" class="seedling-panel" data-testid="seedling-panel">
      <form class="filter-bar" @submit.prevent="checkBatchAvailability()">
        <label class="filter-item">
          <span>苗批编号</span>
          <input v-model="availabilityQuery" data-testid="availability-batch" placeholder="如 BATCH-0001" />
        </label>
        <button class="btn" data-testid="check-availability" type="submit">领苗前核对该批</button>
      </form>
      <p v-if="availabilityError" class="error-text">{{ availabilityError }}</p>
      <article v-if="availability" class="availability-card" data-testid="availability-card">
        <h3>苗批 {{ availability.苗批编号 }}</h3>
        <p>
          <strong :class="availability.已被领用 ? 'flag-claimed' : 'flag-free'">
            {{ availability.已被领用 ? '该批已被领用' : '该批尚未领用' }}
          </strong>
          <span v-if="availability.已领用片区.length">（{{ availability.已领用片区.join('、') }}）</span>
          <span v-if="!availability.台账一致" class="flag-warn">
            台账未汇入，余量按授权单和领苗流水实时核算
          </span>
        </p>
        <dl class="dag-detail">
          <div><dt>苗批数量</dt><dd>{{ availability.苗批数量 }}</dd></div>
          <div><dt>已授权</dt><dd>{{ availability.已授权数量 }}</dd></div>
          <div><dt>已出圃</dt><dd>{{ availability.已出圃数量 }}</dd></div>
          <div><dt>待回报</dt><dd>{{ availability.待回报数量 }}</dd></div>
          <div><dt>已收回</dt><dd>{{ availability.已收回数量 }}</dd></div>
          <div><dt>还可授权</dt><dd>{{ availability.可授权数量 }}</dd></div>
        </dl>
        <ul class="recipient-list">
          <li v-for="recipient in availability.接收方" :key="recipient.授权单号">
            {{ recipient.授权单号 }} · {{ recipient.接收片区 }} · {{ recipient.status }}
            · 有效 {{ recipient.有效数量 }} / 实领 {{ recipient.实领数量 }}
            · 剩余 {{ recipient.剩余可领数量 }} · 待回报 {{ recipient.待回报数量 }}
          </li>
        </ul>
        <p v-if="availability.冲突.length" class="error-text">{{ availability.冲突.join('；') }}</p>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import {
  claimEntry,
  confirmReceipt,
  loadSeedlingAvailability,
  reconcileBatch,
  revokeAuthorization,
} from '@/api/seedling-service'
import type { SeedlingAvailability } from '@/api/seedling-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const claimAction = action === '凭单开工' || action === '登记领苗'
    let result: { ok: boolean; message: string }
    if (claimAction || meta.key === 'seedling_authorization') {
      const payload = claimAction ? await askClaimValues() : {}
      if (claimAction && payload === null) return
      result = await runSeedlingAction(action, row, payload ?? {})
    } else {
      result = await applyAction(meta.key, Number(row.id), action)
    }
    if (!result.ok) throw new Error(result.message)
    await reload()
    if (meta.key === 'seedling_authorization' && availability.value) {
      await checkBatchAvailability(availability.value.苗批编号)
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

function askClaimValues(): Promise<Record<string, string> | null> {
  const authNo = window.prompt('领苗授权单号（如 AUTH-0001）', 'AUTH-0001')
  if (authNo === null || !authNo.trim()) return Promise.resolve(null)
  const area = window.prompt('接收片区（须与授权单一致，如 东坡方案）', '东坡方案')
  if (area === null || !area.trim()) return Promise.resolve(null)
  return Promise.resolve({ 授权单号: authNo.trim(), 接收片区: area.trim() })
}

async function runSeedlingAction(
  action: string,
  row: EntryRow,
  payload: Record<string, string> = {},
) {
  if (meta.key !== 'seedling_authorization') {
    return await applyAction(meta.key, Number(row.id), action, payload)
  }
  switch (action) {
    case '开工领用':
      return await claimEntry(row)
    case '回报装车':
      return await confirmReceipt(row, String(row.运输回执号 ?? ''))
    case '收回授权':
      return await revokeAuthorization(row)
    case '核对余量':
      return await reconcileBatch(row)
    default:
      return await applyAction(meta.key, Number(row.id), action, payload)
  }
}

const availabilityQuery = ref('')
const availability = ref<SeedlingAvailability | null>(null)
const availabilityError = ref('')

async function checkBatchAvailability(batchNo = availabilityQuery.value.trim()) {
  availabilityError.value = ''
  if (!batchNo) {
    availabilityError.value = '请先填写苗批编号'
    return
  }
  availabilityQuery.value = batchNo
  try {
    availability.value = await loadSeedlingAvailability(batchNo)
  } catch (error) {
    availability.value = null
    availabilityError.value = error instanceof Error ? error.message : '苗批核对失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(() => {
  void reload()
  if (meta.key === 'seedling_authorization') {
    void checkBatchAvailability('BATCH-0001')
  }
})
</script>

<style scoped>
.seedling-panel { margin-bottom: 15px; }
.availability-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px;
  margin-bottom: 12px;
}
.flag-claimed { color: #b42318; }
.flag-free { color: #2e7d32; }
.flag-warn { color: #b26a00; margin-left: 8px; font-size: 12px; }
.recipient-list { padding-left: 18px; font-size: 13px; line-height: 1.9; }
</style>
