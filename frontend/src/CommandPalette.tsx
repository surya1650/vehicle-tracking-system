import { CarFront, CornerDownLeft, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useResource, type EventRow } from "./api";

type Target = { key: string; label: string; icon: LucideIcon };

export function CommandPalette({ pages, token, close }: { pages: readonly Target[]; token: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [plate, setPlate] = useState("");
  const [active, setActive] = useState(0);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  useEffect(() => {
    const value = query.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 24);
    const timer = window.setTimeout(() => setPlate(value.length > 1 ? value : ""), 200);
    return () => window.clearTimeout(timer);
  }, [query]);
  const found = useResource<EventRow[]>(plate ? `/vehicles/history?limit=50&plate=${plate}` : null, token);
  const plates = [...new Set(found.data?.map(row => row.registration_number)
    .filter((value): value is string => !!value && value.includes(plate)))].slice(0, 6);
  const text = query.trim().toLowerCase();
  const options = [
    ...pages.filter(page => page.label.toLowerCase().includes(text)).map(page => ({ ...page, hint: "Page" })),
    ...plates.map(value => ({ key: `tracking/${value}`, label: value, icon: CarFront, hint: "Vehicle" })),
  ];
  const current = Math.min(active, options.length - 1);
  function open(key: string) {
    window.location.hash = `/${key}`;
    close();
  }
  function keys(event: KeyboardEvent) {
    if (event.key === "Enter" && options[current]) open(options[current].key);
    else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && options.length) {
      const next = (current + (event.key === "ArrowDown" ? 1 : options.length - 1)) % options.length;
      setActive(next);
      document.getElementById(`palette-${next}`)?.scrollIntoView({ block: "nearest" });
    } else return;
    event.preventDefault();
  }
  return <dialog ref={dialog} className="dialog palette" aria-label="Search" onCancel={event => { event.preventDefault(); close(); }}
    onClick={event => { if (event.target === dialog.current) close(); }}>
    <input autoFocus role="combobox" aria-expanded="true" aria-controls="palette-options" aria-label="Search pages and registrations"
      aria-activedescendant={options.length ? `palette-${current}` : undefined} placeholder="Search a registration or page"
      value={query} onChange={event => { setQuery(event.target.value); setActive(0); }} onKeyDown={keys} />
    <ul id="palette-options" role="listbox" aria-label="Results">{options.map(({ key, label, icon: Icon, hint }, index) => <li key={key} id={`palette-${index}`}
      role="option" aria-selected={index === current} onMouseMove={() => setActive(index)} onClick={() => open(key)}>
      <Icon size={17} /><span className={hint === "Vehicle" ? "plate" : ""}>{label}</span><small>{hint}</small></li>)}</ul>
    <p role="status">{options.length ? <><CornerDownLeft size={13} className="inline" /> to open, Esc to close</>
      : plate && !found.data && !found.error ? "Searching…" : found.error || "No matches"}</p>
  </dialog>;
}
