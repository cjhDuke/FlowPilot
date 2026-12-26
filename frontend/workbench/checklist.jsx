import React, { useEffect, useRef, useState } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createGlisse } from '/vendor/glisse.js'
import { createControls } from '/controls.js'
import { createJellyCollapse } from '/sheet-motion.js'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const JellyCollapse = createJellyCollapse(React)
const kinds = [
  { value: 'test', label: '测试' },
  { value: 'build', label: '构建' },
  { value: 'manual', label: '人工检查' },
]
const blank = () => ({
  id: crypto.randomUUID(),
  name: '',
  requirement: '',
  kind: 'test',
  required: true,
  argv: [],
  cwd: '.',
  timeout: 60,
})
function validItem(x) {
  const hasCommand = x.argv.length > 0 && x.argv[0].trim() && x.argv.every(Boolean)
  const safeDir =
    x.cwd === '.' ||
    (x.cwd &&
      !/[\\:]/.test(x.cwd) &&
      x.cwd
        .split('/')
        .every((part) => part && part !== '.' && part !== '..' && part.toLowerCase() !== '.git'))
  return (
    x.name.trim() &&
    x.requirement.trim() &&
    safeDir &&
    (x.kind === 'manual' ? x.argv.length === 0 : hasCommand) &&
    Number.isInteger(x.timeout) &&
    x.timeout >= 1 &&
    x.timeout <= 600
  )
}

const valid = (items) => items.length <= 20 && items.every(validItem)

export function Checklist({ repoId, token, call, onSaved }) {
  const [items, setItems] = useState([])
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [open, setOpen] = useState(false)
  const epoch = useRef(0)
  const path = '/repositories/' + encodeURIComponent(repoId) + '/checks'

  useEffect(() => {
    const current = ++epoch.current
    setItems([])
    setRevision(0)
    setError('')
    setNotice('')
    setOpen(false)
    if (!repoId || !token)
      return () => {
        epoch.current++
      }
    setBusy(true)
    call(path, token)
      .then((data) => {
        if (epoch.current !== current) return
        setItems(Array.isArray(data.items) ? data.items : [])
        setRevision(data.revision)
      })
      .catch((e) => {
        if (epoch.current === current) setError(e.message || '读取检查清单失败')
      })
      .finally(() => {
        if (epoch.current === current) setBusy(false)
      })
    return () => {
      epoch.current++
    }
  }, [repoId, token, call, path])

  function update(id, key, value) {
    setItems((all) =>
      all.map((x) =>
        x.id === id
          ? { ...x, [key]: value, ...(key === 'kind' && value === 'manual' ? { argv: [] } : {}) }
          : x,
      ),
    )
    setNotice('')
  }
  async function save() {
    if (!valid(items)) {
      setError('请检查必填内容、参数、工作目录和超时设置。')
      return
    }
    const current = epoch.current
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const data = await call(path, token, { method: 'PUT', body: JSON.stringify({ revision, items }) })
      if (epoch.current !== current) return
      setRevision(data.revision)
      onSaved?.(data)
      setNotice('已保存第 ' + data.revision + ' 版，未执行检查。')
    } catch (e) {
      if (epoch.current !== current) return
      const message = e.message || '保存失败'
      setError(/409|冲突|版本已变化/.test(message) ? '此清单已被其他操作修改。请重新载入后再编辑。' : message)
    } finally {
      if (epoch.current === current) setBusy(false)
    }
  }

  async function reload() {
    const current = ++epoch.current
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const data = await call(path, token)
      if (epoch.current === current) {
        setItems(data.items || [])
        setRevision(data.revision)
      }
    } catch (e) {
      if (epoch.current === current) setError(e.message || '重新载入失败')
    } finally {
      if (epoch.current === current) setBusy(false)
    }
  }

  return (
    <section className="fp-checklist">
      <button
        type="button"
        className="fp-checklist-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <strong>项目检查清单</strong>
        <span>{items.length}/20 项</span>
        <span>{open ? '收起' : '展开'}</span>
      </button>
      <JellyCollapse open={open}>
        <div className="fp-checklist-body">
          <p className="fp-checklist-note">保存仅更新检查配置，不会执行检查。请勿在参数中填写密钥。</p>
          <fieldset disabled={busy}>
            {items.length === 0 && (
              <div className="fp-starters">
                {[
                  ['人工检查', []],
                  ['Node 测试', ['node', '--test']],
                  ['Python 测试', ['python', '-m', 'pytest', '-q']],
                ].map(([name, argv]) => (
                  <button key={name} type="button" onClick={() => setItems([{
                    ...blank(), name, argv, kind: argv.length ? 'test' : 'manual',
                    requirement: argv.length ? '项目测试通过，原有功能没有出现新的失败' : '核对修改是否符合本次任务的验收要求',
                  }])}>{name}</button>
                ))}
              </div>
            )}
            {items.map((item) => (
              <article className="fp-check-item" key={item.id}>
                <div className="fp-check-row">
                  <label>
                    检查名称
                    <input
                      value={item.name}
                      maxLength={100}
                      onChange={(e) => update(item.id, 'name', e.target.value)}
                    />
                  </label>
                  <label>
                    类型
                    <Choice
                      aria-label="检查类型"
                      value={item.kind}
                      onValueChange={(v) => update(item.id, 'kind', v)}
                      items={kinds}
                    />
                  </label>
                  <label className="fp-required">
                    <input
                      type="checkbox"
                      checked={item.required}
                      onChange={(e) => update(item.id, 'required', e.target.checked)}
                    />
                    必选
                  </label>
                  <Button
                    size="sm"
                    onClick={() => {
                      setNotice('')
                      setItems((all) => all.filter((x) => x.id !== item.id))
                    }}
                  >
                    删除
                  </Button>
                </div>
                <label>
                  需求说明
                  <textarea
                    value={item.requirement}
                    maxLength={500}
                    rows={2}
                    onChange={(e) => update(item.id, 'requirement', e.target.value)}
                  />
                </label>
                {item.kind !== 'manual' && (
                  <label>
                    程序和参数（每行一项）
                    <textarea
                      placeholder={'python\n-m\npytest'}
                      value={item.argv.join('\n')}
                      rows={2}
                      onChange={(e) => update(item.id, 'argv', e.target.value.split('\n'))}
                    />
                  </label>
                )}
                {item.kind !== 'manual' && <div className="fp-check-row">
                  <label>
                    工作目录
                    <input
                      value={item.cwd}
                      onChange={(e) => update(item.id, 'cwd', e.target.value)}
                      placeholder="."
                    />
                  </label>
                  <label>
                    超时（秒）
                    <input
                      type="number"
                      min="1"
                      max="600"
                      step="1"
                      value={item.timeout}
                      onChange={(e) => update(item.id, 'timeout', Number(e.target.value))}
                    />
                  </label>
                </div>}
              </article>
            ))}
          </fieldset>
          <div className="fp-check-actions">
            <Button
              size="sm"
              disabled={items.length >= 20 || busy}
              onClick={() => {
                setNotice('')
                setItems((all) => [...all, blank()])
              }}
            >
              添加检查
            </Button>
            <span className="fp-check-spacer" />
            <Button size="sm" disabled={busy} onClick={reload}>
              重新载入
            </Button>
            <Button size="sm" variant="filled" disabled={busy} onClick={save}>
              保存配置
            </Button>
          </div>
          {error && (
            <p className="fp-check-error" role="alert">
              {error}
            </p>
          )}
          {notice && (
            <p className="fp-check-notice" role="status">
              {notice}
            </p>
          )}
        </div>
      </JellyCollapse>
    </section>
  )
}
