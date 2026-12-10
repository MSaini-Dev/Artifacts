const panel = document.querySelector('#panel')
let apiOrigin

function element(tag, text) {
  const node = document.createElement(tag)
  node.textContent = text
  return node
}

function button(label, action, secondary = false) {
  const node = element('button', label)
  if (secondary) node.className = 'secondary'
  node.onclick = action
  panel.append(node)
}

async function show(parts) {
  panel.inert = true
  panel.setAttribute('aria-busy', 'true')
  try {
    if (!apiOrigin) {
      const config = await fetch('./config.json')
      if (!config.ok) throw Error()
      apiOrigin = (await config.json()).apiOrigin
    }
    const path = ['/api/guide', ...parts.map(encodeURIComponent)].join('/')
    const response = await fetch(new URL(path, apiOrigin), { credentials: 'omit', signal: AbortSignal.timeout(10000) })
    if (!response.ok) throw Error()
    const data = await response.json()
    panel.replaceChildren()
    if (data.context) panel.append(element('p', data.context))
    panel.append(element('h1', data.title))
    if (data.steps) {
      const list = document.createElement('ol')
      for (const step of data.steps) list.append(element('li', step.minutes + ' min · ' + step.text))
      panel.append(list)
    }
    for (const option of data.choices) button(option.label, () => show([...parts, option.value]))
    if (parts.length) {
      button(data.steps ? 'Start again' : 'Back', () => show(data.steps ? [] : parts.slice(0, -1)), true)
    }
  } catch {
    panel.replaceChildren(element('h1', 'Planner unavailable'), element('p', 'Check your connection and try again.'))
    button('Try again', () => show(parts))
  } finally {
    panel.inert = false
    panel.removeAttribute('aria-busy')
    const heading = panel.querySelector('h1')
    heading.tabIndex = -1
    heading.focus()
  }
}
show([])
