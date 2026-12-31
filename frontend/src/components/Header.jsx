import { useEffect, useRef, useState } from "react";
import { Link, matchPath, useLocation } from "react-router-dom";
import { Telescope, Github, Menu, X } from "lucide-react";

// The one list of links, used by the desktop nav and the phone menu.
// `pages` are the routes that count as being on that link's page.
const NAV_LINKS = [
  { label: "Dashboard", to: "/", pages: ["/", "/alert/:oid"] },
  { label: "Live Sky", to: "/live-sky", pages: ["/live-sky", "/live-sky/:externalId"] },
  { label: "GW Events", to: "/gravitational-waves", pages: ["/gravitational-waves"] },
  { label: "Follow-Up Planner", to: "/followup", pages: ["/followup"] },
  {
    label: "API Docs",
    href: `${import.meta.env.VITE_API_URL || "http://localhost:8000"}/docs`,
  },
  {
    label: "GitHub",
    href: "https://github.com/Namrata-Modha/rubin-scout",
    icon: Github, // desktop shows the icon, the phone menu the word
  },
];

const PHONE_MENU_ID = "phone-menu";

// Tailwind's `md` breakpoint, where the desktop nav takes over
const DESKTOP_QUERY = "(min-width: 768px)";

function NavItem({ link, children, ...props }) {
  if (link.to) {
    return (
      <Link to={link.to} {...props}>
        {children}
      </Link>
    );
  }
  return (
    <a href={link.href} target="_blank" rel="noopener noreferrer" {...props}>
      {children}
    </a>
  );
}

export default function Header() {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButtonRef = useRef(null);
  const location = useLocation();

  // Any navigation closes the menu, including the browser's back button
  useEffect(() => {
    setMenuOpen(false);
  }, [location]);

  useEffect(() => {
    if (!menuOpen) return;

    const onKeyDown = (e) => {
      if (e.key !== "Escape") return;
      setMenuOpen(false);
      menuButtonRef.current?.focus();
    };
    const desktop = window.matchMedia?.(DESKTOP_QUERY);
    const onDesktopChange = (e) => {
      if (e.matches) setMenuOpen(false);
    };

    document.addEventListener("keydown", onKeyDown);
    desktop?.addEventListener("change", onDesktopChange);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      desktop?.removeEventListener("change", onDesktopChange);
    };
  }, [menuOpen]);

  return (
    // max-md:z-[60] puts the phone menu above the chat button, which is z-50
    <header className="border-b border-white/10 bg-cosmos-950/80 backdrop-blur-md sticky top-0 z-50 max-md:z-[60]">
      <div className="max-w-[1600px] mx-auto px-4 h-14 flex items-center justify-between">
        <Link
          to="/"
          className="flex items-center gap-2.5 hover:opacity-80 transition-opacity max-md:min-h-11"
        >
          <Telescope className="w-5 h-5 text-cosmos-400" />
          <span className="font-semibold text-lg tracking-tight">
            Rubin Scout
          </span>
          <span className="text-[10px] font-mono bg-cosmos-800/60 text-cosmos-300 px-1.5 py-0.5 rounded max-md:hidden">
            v0.1
          </span>
        </Link>

        <nav className="hidden md:flex items-center gap-6 text-sm text-white/60">
          {NAV_LINKS.map((link) => (
            <NavItem
              key={link.label}
              link={link}
              aria-label={link.icon && link.label}
              className="hover:text-white transition-colors"
            >
              {link.icon ? <link.icon className="w-4 h-4" /> : link.label}
            </NavItem>
          ))}
        </nav>

        <button
          ref={menuButtonRef}
          type="button"
          aria-expanded={menuOpen}
          aria-controls={PHONE_MENU_ID}
          aria-label={menuOpen ? "Close menu" : "Open menu"}
          onClick={() => setMenuOpen((open) => !open)}
          className="md:hidden w-11 h-11 -mr-3 rounded-lg flex items-center justify-center text-white/60 hover:text-white transition-colors"
        >
          {menuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
        </button>
      </div>

      {/* Stays in the page while closed so aria-controls has a target; `hidden`
          keeps its links out of the tab order. Scrolls inside itself when the
          screen is shorter than the list. */}
      <nav
        id={PHONE_MENU_ID}
        aria-label="Menu"
        hidden={!menuOpen}
        className="md:hidden absolute inset-x-0 top-full max-h-[calc(100svh-3.5rem)] overflow-y-auto overscroll-contain bg-cosmos-950 border-b border-white/10 shadow-xl shadow-black/50"
      >
        <ul className="py-2">
          {NAV_LINKS.map((link) => {
            const isCurrent = link.pages?.some((path) => matchPath(path, location.pathname));
            return (
              <li key={link.label}>
                <NavItem
                  link={link}
                  aria-current={isCurrent ? "page" : undefined}
                  onClick={() => setMenuOpen(false)}
                  className={`flex items-center min-h-11 px-4 py-2 text-base border-l-2 transition-colors ${
                    isCurrent
                      ? "border-cosmos-400 bg-white/[0.06] text-white font-medium"
                      : "border-transparent text-white/70 hover:text-white hover:bg-white/[0.04]"
                  }`}
                >
                  {link.label}
                </NavItem>
              </li>
            );
          })}
        </ul>
      </nav>
    </header>
  );
}
