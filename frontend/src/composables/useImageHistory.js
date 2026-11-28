import { ref, computed } from 'vue'

const API_BASE = '/api'

export function useImageHistory() {
  const images = ref([])        // { image_url, prompt, image_path }
  const currentIndex = ref(-1)  // -1 = 无历史
  const loading = ref(false)
  const total = ref(0)
  const page = ref(1)
  const pageSize = ref(12)
  const totalPages = ref(1)
  let latestRequest = 0

  const currentImage = computed(() => {
    if (currentIndex.value < 0 || currentIndex.value >= images.value.length) return null
    return images.value[currentIndex.value]
  })

  const hasMultiple = computed(() => images.value.length > 1)

  const position = computed(() => {
    const total = images.value.length
    if (total === 0) return ''
    return `${currentIndex.value + 1}/${total}`
  })

  const canGoPrev = computed(() => currentIndex.value < images.value.length - 1)
  const canGoNext = computed(() => currentIndex.value > 0)

  async function fetchHistory({ character = '', requestedPage = 1, requestedPageSize = 12 } = {}) {
    const requestId = ++latestRequest
    loading.value = true
    try {
      const qs = new URLSearchParams({
        page: String(requestedPage),
        page_size: String(requestedPageSize),
      })
      if (character) qs.set('character', character)
      const res = await fetch(`${API_BASE}/image/history?${qs.toString()}`, { cache: 'no-store' })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = await res.json()
      if (requestId !== latestRequest) return false
      images.value = data.items || []
      total.value = Number(data.total) || 0
      page.value = Number(data.page) || 1
      pageSize.value = Number(data.page_size) || requestedPageSize
      totalPages.value = Math.max(1, Number(data.pages) || 1)
      currentIndex.value = images.value.length > 0 ? 0 : -1
      return true
    } catch (e) {
      console.warn('获取生成历史失败:', e)
      if (requestId === latestRequest) {
        images.value = []
        total.value = 0
        page.value = 1
        totalPages.value = 1
        currentIndex.value = -1
      }
      return false
    } finally {
      if (requestId === latestRequest) loading.value = false
    }
  }

  function addImage(url) {
    // 避免重复
    if (images.value.length > 0 && images.value[0].image_url === url) return
    images.value.unshift({ image_url: url, prompt: '', image_path: '' })
    currentIndex.value = 0
  }

  function goToPrev() {
    if (canGoPrev.value) currentIndex.value++
  }

  function goToNext() {
    if (canGoNext.value) currentIndex.value--
  }

  return {
    images,
    currentIndex,
    loading,
    total,
    page,
    pageSize,
    totalPages,
    currentImage,
    hasMultiple,
    position,
    canGoPrev,
    canGoNext,
    fetchHistory,
    addImage,
    goToPrev,
    goToNext,
  }
}
