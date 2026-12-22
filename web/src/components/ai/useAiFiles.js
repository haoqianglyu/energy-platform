// AI 问答的附件托盘：选、查大小和类型、上传、重试、移除。开关 ai_chat_files 关着时界面不调这里的任何东西。
import { computed, reactive, ref } from 'vue'
import { uploadAiFile } from '../../api/client.js'
import { FILES, fileKind, fileProblem } from './chat.js'
import { shrinkImage } from './shrinkImage.js'

let seq = 0
export function useAiFiles(site) {
  const items = ref([])
  const over = ref(0)          // 超出个数、没有添加的有几个
  const free = (x) => { if (x.url) URL.revokeObjectURL(x.url) }
  async function send(x) {
    Object.assign(x, { state: 'up', pct: null, error: '', retry: false })
    try {
      const file = x.kind === 'image' ? await shrinkImage(x.file) : x.file
      const r = await uploadAiFile(site.value, file, (p) => { x.pct = p })
      Object.assign(x, { state: 'ok', id: r.id })
    } catch (e) {
      const kind = e?.status === 422 ? (e.invalid?.type === 'value_error' && e.invalid.msg) || '文件打不开，请另存一份再传' : e?.status === 429 ? '今天的附件额度用完了，明天再传'
        : e?.code === 'bad_image' ? '这张图打不开，请换成 JPG 再传' : { 403: '没有上传权限', 413: '文件太大', 415: '不支持这种文件' }[e?.status]
      Object.assign(x, { state: 'bad', error: kind || '上传失败', retry: !kind })
    }
  }
  function add(list) {
    const all = [...(list || [])], room = Math.max(0, FILES.max - items.value.length)
    over.value = Math.max(0, all.length - room)
    for (const file of all.slice(0, room)) {
      const kind = fileKind(file), error = fileProblem(file)
      const x = reactive({ key: ++seq, file, name: file.name || '粘贴的图片.png', size: file.size, kind, url: kind === 'image' ? URL.createObjectURL(file) : '', state: error ? 'bad' : 'up', pct: null, error, retry: false })
      items.value.push(x)
      if (!error) send(x)
    }
  }
  function remove(x) { over.value = 0; free(x); items.value = items.value.filter((y) => y.key !== x.key) }
  function clear() { over.value = 0; items.value.forEach(free); items.value = [] }
  /** 发出去：托盘清空，返回给气泡用的附件（缩略图地址跟着走，不释放） */
  function take() {
    const out = items.value.map(({ id, name, size, kind, url }) => ({ id, name, size, kind, url, thumb_url: url, state: 'ok' }))
    items.value = []; over.value = 0
    return out
  }
  return { items, over, add, remove, clear, take, retry: send, uploading: computed(() => items.value.some((x) => x.state === 'up')), failed: computed(() => items.value.some((x) => x.state === 'bad')) }
}
