import * as React from "react"

import { cn } from "@/lib/utils"
import { SearchableSelect } from "@/components/ui/searchable-select"

/** Plain text of an <option>'s children, e.g. `{name} ({code})` becomes "Name (CODE)". */
function nodeText(node) {
  if (node == null || typeof node === "boolean") return ""
  if (typeof node === "string" || typeof node === "number") return String(node)
  if (Array.isArray(node)) return node.map(nodeText).join("")
  if (React.isValidElement(node)) return nodeText(node.props.children)
  return ""
}

/** Turn <option>/<optgroup>/fragment children into SearchableSelect options. */
function collectOptions(children, out = [], groupLabel = "") {
  React.Children.forEach(children, (child) => {
    if (!React.isValidElement(child)) return
    if (child.type === React.Fragment) {
      collectOptions(child.props.children, out, groupLabel)
    } else if (child.type === "optgroup") {
      collectOptions(child.props.children, out, child.props.label || "")
    } else if (child.type === "option") {
      const label = nodeText(child.props.children)
      const rawValue = child.props.value !== undefined ? child.props.value : label
      out.push({
        value: String(rawValue),
        label,
        keywords: groupLabel,
        disabled: Boolean(child.props.disabled),
      })
    }
  })
  return out
}

const LAYOUT_ONLY = /^(-?m[trblxy]?-|w-|min-w-|max-w-|flex$|flex-|grow|shrink|basis-|col-|row-|self-|justify-self-|order-)/
const HAS_WIDTH = /^(w|min-w)-/

/** Split a className into the classes that size/position the control and the rest. */
function splitClasses(className) {
  const layout = []
  const rest = []
  let hasWidth = false
  String(className || "")
    .split(/\s+/)
    .filter(Boolean)
    .forEach((token) => {
      const bare = token.replace(/^(?:[a-z0-9-]+:)+/, "")
      if (LAYOUT_ONLY.test(bare)) {
        layout.push(token)
        if (HAS_WIDTH.test(bare)) hasWidth = true
      } else {
        rest.push(token)
      }
    })
  return { layout: layout.join(" "), rest: rest.join(" "), hasWidth }
}

/**
 * Searchable drop-in for a native <select>. Keep the same <option> children and an
 * `onChange(event)` handler that reads `event.target.value`; every list gets a search box.
 */
export const SearchSelect = React.forwardRef(function SearchSelect(
  {
    id,
    name,
    value,
    onChange,
    children,
    className,
    disabled = false,
    required = false,
    placeholder,
    searchPlaceholder = "Search…",
    ...rest
  },
  ref
) {
  const options = React.useMemo(() => collectOptions(children), [children])
  const current = value == null ? "" : String(value)
  const hasCurrent = options.some((option) => option.value === current)
  // A native <select> with an unknown value shows its first option.
  const shown = hasCurrent ? current : options[0]?.value ?? ""

  const handleChange = (next) => {
    if (!onChange) return
    onChange({ target: { value: next, name, id }, currentTarget: { value: next, name, id } })
  }

  const { layout, rest: look, hasWidth } = splitClasses(className)

  return (
    <span
      ref={ref}
      className={cn("relative inline-block max-w-full align-middle", !hasWidth && "min-w-[8rem]", layout)}
    >
      <SearchableSelect
        id={id}
        value={shown}
        onChange={handleChange}
        options={options}
        disabled={disabled}
        placeholder={placeholder || "Select"}
        searchPlaceholder={searchPlaceholder}
        emptyText="No matches."
        triggerClassName={cn(
          "h-10 rounded-md border border-input bg-card px-3 text-sm text-foreground disabled:bg-muted",
          look,
          "w-full"
        )}
        {...rest}
      />
      {required ? (
        <input
          tabIndex={-1}
          aria-hidden="true"
          required
          value={current}
          onChange={() => {}}
          className="pointer-events-none absolute inset-x-0 bottom-0 h-px w-full opacity-0"
        />
      ) : null}
    </span>
  )
})

export default SearchSelect
