// Measures the Terminal's study print page and the study page it draws (EpochClientPortal
// StudyPrintPage and the dashboard's own components, ENG-3313). The print page draws the saved
// result with the study page's components, so both are measured the same way and compared.
// Called by Playwright as `page.evaluate(source, input)`, where input is a mode or
// `{ mode, urls }`; returns plain JSON.
async (input) => {
  const mode = typeof input === "string" ? input : input.mode
  const article = document.querySelector("article[data-print-layout]")
  const text = (node) => (node ? node.textContent.replace(/\s+/g, " ").trim() : null)
  const COLUMNS_LABEL = /\((Columns? \d+(?:–\d+)? of \d+)\)$/

  // Only what a reader sees: not a hidden tab (a backtest's Trades view), not inside `skip`.
  const visible = (element, skip) =>
    !element.closest("[hidden]") && !skip.some((part) => part && part.contains(element))

  // The Chart Container an element is in: a section labelled by its h3 title.
  const containerHeading = (section) => {
    const heading = document.getElementById(section.getAttribute("aria-labelledby") || "")
    return heading && heading.tagName === "H3" ? heading : null
  }

  // A printed table: its column-part label (from its caption), its rows, and the row-limit line
  // printed after it. A part's own box holds one table, so the line is looked for no further out.
  const tableFacts = (table) => {
    const caption = text(table.querySelector("caption")) || ""
    let limit = null
    for (let box = table.parentElement; box && box.querySelectorAll("table").length === 1; box = box.parentElement) {
      const line = [...box.children].find((child) => child.tagName === "P" && text(child).startsWith("Showing "))
      if (line) {
        limit = text(line)
        break
      }
    }
    return {
      caption,
      label: caption.match(COLUMNS_LABEL)?.[1] ?? null,
      header_cells: table.querySelectorAll("thead th").length,
      headers: [...table.querySelectorAll("thead th")].map(text),
      body_rows: table.querySelectorAll("tbody tr").length,
      first_row: [...(table.querySelector("tbody tr")?.children ?? [])].map(text),
      limit_line: limit,
    }
  }

  // The dashboard as drawn: its section headings, its exhibits (charts and tables, each a Chart
  // Container) in order with the section above them, a split chart's panels, the summary's metric
  // groups, its web links, any control left on the page and anything still drawing.
  const measure = (root, skip = []) => {
    if (!root) return { found: false }
    const headings = []
    const exhibits = []
    let section = null
    for (const node of root.querySelectorAll("h2, section[aria-labelledby]")) {
      if (!visible(node, skip)) continue
      if (node.tagName === "H2") {
        section = text(node)
        headings.push(section)
        continue
      }
      const heading = containerHeading(node)
      // A split chart's panels are measured with the chart they belong to.
      if (!heading || node.parentElement?.closest("[data-multi-key-chart-panels]")) continue
      const grid = node.querySelector("[data-multi-key-chart-panels]")
      const panels = grid
        ? [...grid.querySelectorAll(":scope > section")].map((panel) => {
            const inner = panel.querySelector("section[aria-labelledby]")
            return {
              title: text(inner ? containerHeading(inner) : null),
              canvases: panel.querySelectorAll("canvas").length,
            }
          })
        : []
      exhibits.push({
        title: text(heading),
        section,
        panels,
        canvases: grid ? 0 : node.querySelectorAll("canvas").length,
        tables: [...node.querySelectorAll("table")].map(tableFacts),
        cards: node.querySelectorAll("dl").length,
        text: (text(node) || "").slice(0, 300),
      })
    }
    const inside = (element) => visible(element, skip)
    return {
      found: true,
      headings,
      exhibits,
      metric_groups: [...root.querySelectorAll("[role=group][aria-label]")]
        .filter(inside)
        .map((group) => group.getAttribute("aria-label")),
      links: [...root.querySelectorAll("a[href]")]
        .filter(inside)
        .map((link) => [text(link), link.getAttribute("href")])
        .filter(([, href]) => /^https?:\/\//i.test(href || "")),
      controls: [...root.querySelectorAll("button, select, input, [role=radio], [role=checkbox], [role=switch]")]
        .filter(inside)
        .map((control) => control.getAttribute("aria-label") || text(control) || control.tagName.toLowerCase())
        .filter((name) => !String(name).startsWith("Sort by ")),
      pending: [...root.querySelectorAll("[data-export-pending], [data-skeleton]")].filter(inside).length,
    }
  }

  // The print page: its cover, any notice under it, and the dashboard it draws.
  const describe = () => {
    if (!article) return { found: false }
    const header = article.querySelector(":scope > header")
    const cover = header
      ? {
          title: text(header.querySelector("h1")),
          exported: text(header.querySelector(":scope > div > p")),
          facts: header.querySelector(":scope > p")?.textContent ?? null,
          question: text(header.querySelector("h1")?.parentElement?.querySelector(":scope > :not(h1)")),
        }
      : null
    return {
      found: true,
      cover,
      notices: [...article.querySelectorAll(":scope > p")].map(text),
      dark: document.documentElement.classList.contains("dark"),
      body_ready: document.body.dataset.exportReady ?? null,
      ...measure(article, [header]),
    }
  }

  // The study page's dashboard: the run view, without its page header or trained models.
  const dashboard = () => {
    const root = document.querySelector("[data-study-run]")
    const skip = [...document.querySelectorAll("[data-page-header], #trained-models")]
    return measure(root, skip)
  }

  // Each image decoded and sampled: a blank or empty PNG has (almost) one colour.
  const sample = (source, width, height) => {
    const canvas = document.createElement("canvas")
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext("2d", { willReadFrequently: true })
    context.drawImage(source, 0, 0, width, height)
    const pixels = context.getImageData(0, 0, width, height).data
    const counts = new Map()
    for (let i = 0; i < pixels.length; i += 4) {
      const key =
        ((pixels[i] >> 3) << 15) | ((pixels[i + 1] >> 3) << 10) | ((pixels[i + 2] >> 3) << 5) | (pixels[i + 3] >> 3)
      counts.set(key, (counts.get(key) ?? 0) + 1)
    }
    const background = Math.max(...counts.values())
    return {
      decoded: true,
      sampled: [width, height],
      distinct_colors: counts.size,
      non_background: Number((1 - background / (width * height)).toFixed(5)),
    }
  }

  // The export data's chart images (PNG data URLs), as Markdown and HTML embed them.
  const imageStats = async (urls) => {
    const results = []
    for (const [index, url] of urls.entries()) {
      const img = new Image()
      const entry = { index }
      try {
        img.src = url
        await img.decode()
        entry.natural_width = img.naturalWidth
        entry.natural_height = img.naturalHeight
        const scale = Math.min(1, 720 / Math.max(1, img.naturalWidth))
        Object.assign(
          entry,
          sample(img, Math.max(1, Math.round(img.naturalWidth * scale)), Math.max(1, Math.round(img.naturalHeight * scale)))
        )
      } catch (error) {
        entry.decoded = false
        entry.error = String(error).slice(0, 200)
      }
      results.push(entry)
    }
    return results
  }

  // The charts the print page drew: each canvas sampled, with the chart (or panel) it belongs to.
  const canvasStats = () => {
    if (!article) return []
    return [...article.querySelectorAll("canvas")].map((canvas, index) => {
      const owner = canvas.closest("section[aria-labelledby]")
      const entry = { index, title: text(owner ? containerHeading(owner) : null), width: canvas.width, height: canvas.height }
      try {
        Object.assign(entry, sample(canvas, Math.max(1, Math.min(canvas.width, 720)), Math.max(1, Math.round(canvas.height * Math.min(1, 720 / Math.max(1, canvas.width))))))
      } catch (error) {
        entry.decoded = false
        entry.error = String(error).slice(0, 200)
      }
      return entry
    })
  }

  // Words a cell breaks across lines other than after a hyphen, slash, comma or a
  // thousands separator's break point: "Succes|s", "N|o|v", "32.3|%".
  const SOFT_BREAK = /[-–—/,]/
  const brokenWords = (cell) => {
    const found = []
    const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      for (const match of node.data.matchAll(/[^\s​]{2,}/g)) {
        const range = document.createRange()
        range.setStart(node, match.index)
        range.setEnd(node, match.index + match[0].length)
        if ([...range.getClientRects()].filter((r) => r.width > 0).length < 2) continue
        let top = null
        const pieces = [""]
        for (let i = 0; i < match[0].length; i++) {
          range.setStart(node, match.index + i)
          range.setEnd(node, match.index + i + 1)
          const box = range.getBoundingClientRect()
          if (top !== null && box.width > 0 && box.top - top > 2 && !SOFT_BREAK.test(match[0][i - 1])) pieces.push("")
          if (box.width > 0) top = box.top
          pieces[pieces.length - 1] += match[0][i]
        }
        if (pieces.length > 1) found.push(pieces.join("|"))
      }
    }
    return found
  }

  // Under print media at a page's printable width: does any cell's content run past
  // its column, any table past the page, or any word break inside itself?
  const tableOverflow = () => {
    if (!article) return []
    const page = article.getBoundingClientRect()
    return [...article.querySelectorAll("table")].map((table, index) => {
      const facts = tableFacts(table)
      const owner = table.closest("section[aria-labelledby]")
      const rect = table.getBoundingClientRect()
      const cells = []
      const broken = []
      for (const cell of table.querySelectorAll("th, td")) {
        for (const word of brokenWords(cell))
          broken.push({ row: cell.parentElement.rowIndex, column: cell.cellIndex, word })
        const box = cell.getBoundingClientRect()
        let widest = cell.scrollWidth - cell.clientWidth
        for (const child of cell.querySelectorAll("*")) {
          const inner = child.getBoundingClientRect()
          widest = Math.max(widest, inner.right - box.right, box.left - inner.left)
        }
        if (widest > 1)
          cells.push({
            row: cell.parentElement.rowIndex,
            column: cell.cellIndex,
            text: text(cell).slice(0, 80),
            overflow_px: Math.round(widest),
          })
      }
      const wrapper = table.parentElement
      return {
        index,
        title: text(owner ? containerHeading(owner) : null),
        label: facts.label,
        columns: table.querySelectorAll("thead th").length,
        table_width: Math.round(rect.width),
        page_width: Math.round(page.width),
        past_page_px: Math.round(Math.max(rect.right - page.right, page.left - rect.left, 0)),
        clipped_px: Math.max(0, table.scrollWidth - wrapper.clientWidth),
        overflowing_cells: cells.length,
        examples: cells.slice(0, 5),
        broken_words: broken.length,
        broken_examples: broken.slice(0, 8),
      }
    })
  }

  // The page as printed: the colour behind it, under print media.
  const pageColour = () => ({
    dark: document.documentElement.classList.contains("dark"),
    html_background: getComputedStyle(document.documentElement).backgroundColor,
    body_background: getComputedStyle(document.body).backgroundColor,
  })

  // Under print media at a page's printable width: does any drawn chart run past the page?
  const canvasFit = () => {
    if (!article) return []
    const page = article.getBoundingClientRect()
    return [...article.querySelectorAll("canvas")].map((canvas, index) => {
      const owner = canvas.closest("section[aria-labelledby]")
      const rect = canvas.getBoundingClientRect()
      return {
        index,
        title: text(owner ? containerHeading(owner) : null),
        past_page_px: Math.round(Math.max(rect.right - page.right, page.left - rect.left, 0)),
      }
    })
  }

  if (mode === "describe") return describe()
  if (mode === "canvasFit") return canvasFit()
  if (mode === "dashboard") return dashboard()
  if (mode === "imageStats") return imageStats(input.urls || [])
  if (mode === "canvasStats") return canvasStats()
  if (mode === "tableOverflow") return tableOverflow()
  if (mode === "pageColour") return pageColour()
  throw new Error(`Unknown mode ${mode}`)
}
