<script setup lang="ts">
/**
 * 公司简况面板：个股详情页使用。
 *
 * 数据来自巨潮资讯的公司概况（`stock_profile_cninfo`）与同花顺主营介绍
 * （`stock_zyjs_ths`），字段在 `AshareStockProfile` 里定义。
 */
import { computed } from 'vue'
import { compact } from '@/utils/format'
import type { AshareStockProfile } from '@/types'

const props = withDefaults(
  defineProps<{
    profile: AshareStockProfile | null
    loading?: boolean
  }>(),
  { loading: false },
)

const facts = computed(() => {
  const item = props.profile
  if (!item) return [] as Array<{ label: string; value: string }>
  return [
    { label: '公司全称', value: item.full_name },
    { label: '英文名称', value: item.english_name },
    { label: '曾用简称', value: item.former_name },
    { label: '所属行业', value: item.industry },
    { label: '所属市场', value: item.market },
    { label: '法人代表', value: item.legal_person },
    { label: '注册资本', value: item.registered_capital ? `${compact(item.registered_capital)}元` : '' },
    { label: '成立日期', value: item.found_date },
    { label: '上市日期', value: item.list_date },
    { label: 'H 股', value: item.h_code ? `${item.h_code} ${item.h_name}` : '' },
    { label: '联系电话', value: item.phone },
    { label: '电子邮箱', value: item.email },
    { label: '传真', value: item.fax },
    { label: '邮政编码', value: item.postcode },
    { label: '注册地址', value: item.address },
    { label: '办公地址', value: item.office_address },
  ].filter((item) => item.value)
})

const website = computed(() => {
  const raw = String(props.profile?.website ?? '').trim()
  if (!raw) return ''
  return /^https?:\/\//i.test(raw) ? raw : `http://${raw}`
})

const indices = computed(() =>
  String(props.profile?.indices ?? '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean),
)
</script>

<template>
  <el-card shadow="never" v-loading="loading">
    <template #header>
      <div class="card-head">
        <span class="section-title">公司简况</span>
        <span class="muted">巨潮资讯 · 同花顺</span>
      </div>
    </template>

    <template v-if="profile">
      <div class="hero">
        <div class="hero-name">{{ profile.a_name || profile.full_name }}</div>
        <div class="hero-sub">{{ profile.a_code }} · {{ profile.industry || '--' }}</div>
      </div>

      <el-descriptions :column="1" size="small" border class="facts">
        <el-descriptions-item v-for="item in facts" :key="item.label" :label="item.label">
          <span class="value">{{ item.value }}</span>
        </el-descriptions-item>
        <el-descriptions-item v-if="website" label="公司官网">
          <a :href="website" target="_blank" rel="noopener noreferrer">{{ profile.website }}</a>
        </el-descriptions-item>
      </el-descriptions>

      <div v-if="profile.main_business" class="block">
        <div class="block-label">主营业务</div>
        <div class="block-text">{{ profile.main_business }}</div>
        <div v-if="profile.products || profile.product_types" class="tags">
          <el-tag v-if="profile.product_types" size="small" type="info" effect="plain">
            {{ profile.product_types }}
          </el-tag>
          <el-tag v-for="item in String(profile.products || '').split('、').filter(Boolean)" :key="item" size="small">
            {{ item }}
          </el-tag>
        </div>
      </div>

      <el-collapse v-if="profile.business_scope || profile.intro" class="more">
        <el-collapse-item v-if="profile.business_scope" title="经营范围" name="scope">
          <div class="block-text">{{ profile.business_scope }}</div>
        </el-collapse-item>
        <el-collapse-item v-if="profile.intro" title="公司简介" name="intro">
          <div class="block-text">{{ profile.intro }}</div>
        </el-collapse-item>
      </el-collapse>

      <div v-if="indices.length" class="block">
        <div class="block-label">入选指数</div>
        <div class="tags">
          <el-tag v-for="item in indices" :key="item" size="small" effect="plain">{{ item }}</el-tag>
        </div>
      </div>
    </template>

    <el-empty v-else-if="!loading" description="公司简况本次未获取到" :image-size="60" />
  </el-card>
</template>

<style scoped>
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.muted {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.hero {
  margin-bottom: 12px;
}

.hero-name {
  font-size: 16px;
  font-weight: 600;
}

.hero-sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--qp-muted);
}

.facts :deep(.el-descriptions__label) {
  width: 76px;
  font-size: 12px;
  color: var(--qp-muted);
}

.facts :deep(.el-descriptions__content) {
  font-size: 12px;
}

.value {
  word-break: break-all;
}

.block {
  margin-top: 14px;
}

.block-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--qp-muted);
  margin-bottom: 6px;
}

.block-text {
  font-size: 12px;
  line-height: 1.75;
  color: var(--qp-text-2);
  white-space: pre-wrap;
  word-break: break-word;
}

.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.more {
  margin-top: 12px;
}

.more :deep(.el-collapse-item__header) {
  font-size: 12px;
  font-weight: 600;
  color: var(--qp-muted);
}

/* 详情页侧栏宽度有限，金额等长文本允许换行 */
a {
  color: var(--qp-accent-text);
  word-break: break-all;
}
</style>
