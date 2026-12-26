// Keep wide diagnostic tables reachable from a keyboard, including after zoom.
function stickyHeaderFor(box) {
  return box.querySelector(":scope > .sticky-col > thead > tr > th:first-child");
}

function syncStickyColWidth(box) {
  const sticky = stickyHeaderFor(box);
  if (!sticky) return;
  const width = sticky.offsetWidth;
  if (width > 0) box.style.setProperty("--sticky-col-width", `${width + 1}px`);
  else box.style.removeProperty("--sticky-col-width");
}

const tblRegionManaged = typeof WeakMap === "function" ? new WeakMap() : null;
let tblRegionHeadingCounter = 0;

function getAttr(el, name) {
  return typeof el.getAttribute === "function" ? el.getAttribute(name) : null;
}

function setAttr(el, name, value) {
  if (typeof el.setAttribute === "function") el.setAttribute(name, value);
}

function removeAttr(el, name) {
  if (typeof el.removeAttribute === "function") el.removeAttribute(name);
}

function getManagedFlag(box, key) {
  if (box.dataset) return box.dataset[key] === "1";
  const flags = tblRegionManaged && tblRegionManaged.get(box);
  return Boolean(flags && flags[key]);
}

function setManagedFlag(box, key, active) {
  if (box.dataset) {
    if (active) box.dataset[key] = "1";
    else delete box.dataset[key];
    return;
  }
  if (!tblRegionManaged) return;
  let flags = tblRegionManaged.get(box);
  if (active) {
    if (!flags) {
      flags = {};
      tblRegionManaged.set(box, flags);
    }
    flags[key] = true;
  } else if (flags) {
    delete flags[key];
  }
}

function hasNonEmptyText(el) {
  return Boolean(el && typeof el.textContent === "string" && el.textContent.trim().length > 0);
}

function isTableBox(el) {
  return Boolean(
    (el.classList && el.classList.contains("tbl-box")) ||
      (typeof el.matches === "function" && el.matches(".tbl-box"))
  );
}

function findTableHeading(box) {
  let prev = box.previousElementSibling;
  while (prev) {
    if (isTableBox(prev)) break;
    const tag = prev.tagName ? prev.tagName.toUpperCase() : "";
    if (/^H[2-6]$/.test(tag)) {
      if (hasNonEmptyText(prev)) return prev;
      break;
    }
    prev = prev.previousElementSibling;
  }

  const section = typeof box.closest === "function" ? box.closest("section") : null;
  if (section && typeof section.querySelector === "function") {
    const secheadHeading = section.querySelector(".sechead h2");
    if (hasNonEmptyText(secheadHeading)) return secheadHeading;
    const directHeading = section.querySelector(":scope > h2");
    if (hasNonEmptyText(directHeading)) return directHeading;
  }

  if (typeof document.querySelector === "function") {
    const pageHeading = document.querySelector("main h1, h1");
    if (hasNonEmptyText(pageHeading)) return pageHeading;
  }

  return null;
}

function ensureHeadingId(heading) {
  if (heading.id) return heading.id;
  let candidate;
  do {
    tblRegionHeadingCounter += 1;
    candidate = `tbl-region-heading-${tblRegionHeadingCounter}`;
  } while (typeof document.getElementById === "function" && document.getElementById(candidate));
  heading.id = candidate;
  return candidate;
}

function applyTableRegion(box) {
  if (getAttr(box, "role") === null) {
    setAttr(box, "role", "region");
    setManagedFlag(box, "tblRegionRole", true);
  }

  const hasAuthorLabel =
    (getAttr(box, "aria-labelledby") !== null && !getManagedFlag(box, "tblRegionLabelledby")) ||
    (getAttr(box, "aria-label") !== null && !getManagedFlag(box, "tblRegionLabel"));
  if (hasAuthorLabel) return;

  const heading = findTableHeading(box);
  if (heading) {
    const headingId = ensureHeadingId(heading);
    setAttr(box, "aria-labelledby", headingId);
    setManagedFlag(box, "tblRegionLabelledby", true);
    if (getManagedFlag(box, "tblRegionLabel")) {
      removeAttr(box, "aria-label");
      setManagedFlag(box, "tblRegionLabel", false);
    }
  } else {
    if (getManagedFlag(box, "tblRegionLabelledby")) {
      removeAttr(box, "aria-labelledby");
      setManagedFlag(box, "tblRegionLabelledby", false);
    }
    setAttr(box, "aria-label", "Scrollable table");
    setManagedFlag(box, "tblRegionLabel", true);
  }
}

function clearTableRegion(box) {
  if (getManagedFlag(box, "tblRegionRole")) {
    removeAttr(box, "role");
    setManagedFlag(box, "tblRegionRole", false);
  }
  if (getManagedFlag(box, "tblRegionLabelledby")) {
    removeAttr(box, "aria-labelledby");
    setManagedFlag(box, "tblRegionLabelledby", false);
  }
  if (getManagedFlag(box, "tblRegionLabel")) {
    removeAttr(box, "aria-label");
    setManagedFlag(box, "tblRegionLabel", false);
  }
}

function updateTableFocus() {
  for (const box of document.querySelectorAll(".tbl-box")) {
    if (box.scrollWidth > box.clientWidth) {
      box.tabIndex = 0;
      applyTableRegion(box);
    } else {
      removeAttr(box, "tabindex");
      clearTableRegion(box);
    }
    syncStickyColWidth(box);
  }
}

document.addEventListener("focusin", (event) => {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const box = target.closest(".tbl-box");
  if (!box || target === box) return;
  const sticky = stickyHeaderFor(box);
  if (!sticky || target === sticky || sticky.contains(target)) return;
  const overlap = sticky.getBoundingClientRect().right - target.getBoundingClientRect().left;
  if (overlap > 0) {
    const scale = box.offsetWidth > 0 ? box.getBoundingClientRect().width / box.offsetWidth : 1;
    box.scrollLeft -= Math.ceil(overlap / scale);
  }
});

updateTableFocus();
document.fonts.ready.then(updateTableFocus);
window.addEventListener("resize", updateTableFocus);
if (typeof ResizeObserver === "function") {
  const stickyObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const box = entry.target.closest(".tbl-box");
      if (box) syncStickyColWidth(box);
    }
  });
  for (const sticky of document.querySelectorAll(".tbl-box > .sticky-col > thead > tr > th:first-child")) {
    stickyObserver.observe(sticky);
  }
}

document.querySelectorAll("table.data").forEach(function (table) {
  var tbody = table.tBodies[0];
  if (!tbody) return;
  var original = Array.prototype.slice.call(tbody.rows);
  table.querySelectorAll("th.sortable").forEach(function (th) {
    var index = th.cellIndex;
    th.removeAttribute("tabindex");
    th.removeAttribute("role");
    var btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("type", "button");
    while (th.firstChild) {
      btn.appendChild(th.firstChild);
    }
    th.appendChild(btn);
    function go() {
      var order =
        th.getAttribute("aria-sort") === "ascending"
          ? "descending"
          : th.getAttribute("aria-sort") === "descending"
            ? null
            : "ascending";
      table.querySelectorAll("th").forEach(function (other) {
        other.removeAttribute("aria-sort");
      });
      if (!order) {
        original.forEach(function (row) {
          tbody.appendChild(row);
        });
        if (window.__paginate) window.__paginate.reset();
        return;
      }
      th.setAttribute("aria-sort", order);
      var dir = order === "ascending" ? 1 : -1;
      var numeric = th.dataset.type === "numeric";
      Array.prototype.slice
        .call(tbody.rows)
        .sort(function (a, b) {
          var av = value(a.cells[index]);
          var bv = value(b.cells[index]);
          return numeric ? dir * (num(av) - num(bv)) : dir * av.localeCompare(bv);
        })
        .forEach(function (row) {
          tbody.appendChild(row);
        });
      if (window.__paginate) window.__paginate.reset();
    }
    btn.addEventListener("click", go);
  });
  function value(cell) {
    return (cell.dataset.sort || cell.dataset.value || cell.textContent).trim();
  }
  function num(value) {
    return parseFloat(value.replace(/[^0-9.-]/g, "")) || 0;
  }
});
document.querySelectorAll("[data-filter-table]").forEach(function (input) {
  input.addEventListener("input", function () {
    var query = input.value.toLowerCase(),
      name = input.dataset.filterTable,
      selector = "#" + name + ", table[data-filter-group='" + name + "']",
      tables = document.querySelectorAll(selector),
      total = 0,
      visible = 0;
    tables.forEach(function (table) {
      table.querySelectorAll("tbody tr").forEach(function (row) {
        row.hidden = row.textContent.toLowerCase().indexOf(query) === -1;
        total += 1;
        if (!row.hidden) visible += 1;
      });
    });
    document.querySelectorAll("[data-section-of='" + name + "']").forEach(function (section) {
      section.hidden = !section.querySelector("tbody tr:not([hidden])");
    });
    var count = document.querySelector("[data-count-for='" + name + "']");
    if (count) {
      count.textContent = visible + " of " + total + " shown";
    }
    var empty = document.querySelector("[data-empty-for='" + name + "']");
    if (empty) {
      empty.hidden = !(total > 0 && visible === 0);
    }
    if (window.__paginate) window.__paginate.reset();
    updateTableFocus();
  });
});
document.querySelectorAll("[data-expands]").forEach(function (btn) {
  var target = document.getElementById(btn.dataset.expands);
  if (!target) return;
  target.hidden = true;
  if (
    typeof btn.getAttribute === "function" &&
    !btn.getAttribute("aria-controls") &&
    typeof btn.setAttribute === "function"
  ) {
    btn.setAttribute("aria-controls", btn.dataset.expands);
  }
  btn.addEventListener("click", function () {
    target.hidden = !target.hidden;
    btn.setAttribute("aria-expanded", String(!target.hidden));
    var search = target.hidden ? /^Hide\b/ : /^Show\b/;
    var replacement = target.hidden ? "Show" : "Hide";
    btn.textContent = btn.textContent.replace(search, replacement);
    if (typeof btn.getAttribute === "function") {
      var label = btn.getAttribute("aria-label");
      if (label) {
        btn.setAttribute("aria-label", label.replace(search, replacement));
      }
    }
    btn.classList.toggle("btn-primary", !target.hidden);
    updateTableFocus();
  });
});

(function initPagination() {
  function findById(id) {
    if (typeof document.getElementById === "function") return document.getElementById(id);
    if (typeof document.querySelector === "function") return document.querySelector("#" + id);
    return document.querySelectorAll("#" + id)[0] || null;
  }

  var table = findById("metrics-table");
  var pager = findById("pagination");
  var previous = findById("prev-page");
  var next = findById("next-page");
  var info =
    (pager && typeof pager.querySelector === "function" ? pager.querySelector(".page-info") : null) ||
    (typeof document.querySelector === "function" ? document.querySelector("#pagination .page-info") : null) ||
    document.querySelectorAll("#pagination .page-info")[0] ||
    null;
  if (!table || !table.tBodies || !table.tBodies[0] || !pager || !previous || !next || !info) return;

  var current = 1;
  var size = 50;

  function render() {
    var rows = Array.prototype.slice.call(table.tBodies[0].rows);
    var visibleCount = 0;
    var seen = 0;
    rows.forEach(function (row) {
      if (!row.hidden) visibleCount += 1;
    });
    var pages = Math.max(1, Math.ceil(visibleCount / size));
    current = Math.min(Math.max(1, current), pages);
    var first = (current - 1) * size;
    var last = current * size;
    rows.forEach(function (row) {
      if (row.hidden) {
        row.style.display = "none";
        return;
      }
      row.style.display = seen >= first && seen < last ? "" : "none";
      seen += 1;
    });
    var nextText = "Page " + current + " of " + pages;
    if (info.textContent !== nextText) {
      info.textContent = nextText;
    }
    previous.setAttribute("aria-disabled", String(current === 1));
    next.setAttribute("aria-disabled", String(current === pages));
  }

  previous.addEventListener("click", function (event) {
    if (previous.getAttribute("aria-disabled") === "true") {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      return;
    }
    current -= 1;
    render();
  });

  next.addEventListener("click", function (event) {
    if (next.getAttribute("aria-disabled") === "true") {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      return;
    }
    current += 1;
    render();
  });

  window.__paginate = {
    reset: function () {
      current = 1;
      render();
    },
  };
  render();
})();
