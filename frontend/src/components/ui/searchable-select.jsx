import * as React from "react"
import { Check, ChevronsUpDown } from "lucide-react"

import { cn } from "@/lib/utils"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command"

// Every word typed must appear somewhere in the label, keywords or hint (the option id is never searched).
function matchesAllWords(_value, search, keywords = []) {
  const words = String(search || "").toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return 1
  const text = keywords.join(" ").toLowerCase()
  return words.every((word) => text.includes(word)) ? 1 : 0
}

/**
 * A drop-down with a search box. Options are `{ value, label, keywords?, hint? }`.
 * `keywords` (for example an item code) is searched but not shown; `hint` is shown under the label.
 */
export function SearchableSelect({
  id,
  value,
  onChange,
  options,
  placeholder = "Select",
  searchPlaceholder = "Search…",
  emptyText = "Nothing found.",
  disabled = false,
  className,
  triggerClassName,
  ...rest
}) {
  const [open, setOpen] = React.useState(false)
  const selected = options.find((option) => option.value === value)
  const listId = `${id || "searchable"}-list`

  return (
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <button
          id={id}
          type="button"
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          disabled={disabled}
          className={cn(
            "flex w-full items-center justify-between gap-2 text-left text-sm disabled:cursor-not-allowed disabled:opacity-60",
            triggerClassName ||
              "h-10 rounded-md border border-slate-200 bg-white px-2 disabled:bg-slate-50",
            className
          )}
          {...rest}
        >
          <span className={cn("truncate", !selected && "text-muted-foreground")}>
            {selected ? selected.label : placeholder}
          </span>
          <ChevronsUpDown className="h-4 w-4 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        className="z-[70] w-[var(--radix-popover-trigger-width)] min-w-[16rem] p-0"
        align="start"
        onWheel={(event) => event.stopPropagation()}
      >
        <Command filter={matchesAllWords}>
          <CommandInput placeholder={searchPlaceholder} />
          <CommandList id={listId}>
            <CommandEmpty>{emptyText}</CommandEmpty>
            <CommandGroup>
              {options.map((option) => (
                <CommandItem
                  key={option.value}
                  value={String(option.value)}
                  keywords={[option.label, option.keywords || "", option.hint || ""]}
                  disabled={option.disabled}
                  onSelect={() => {
                    onChange(option.value)
                    setOpen(false)
                  }}
                >
                  <Check className={cn("h-4 w-4", value === option.value ? "opacity-100" : "opacity-0")} />
                  <span className="flex min-w-0 flex-col">
                    <span className="truncate">{option.label}</span>
                    {option.hint ? (
                      <span className="text-xs text-muted-foreground">{option.hint}</span>
                    ) : null}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  )
}
