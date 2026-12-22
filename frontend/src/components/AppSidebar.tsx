"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  Building2,
  BookOpen,
  Clock,
  FileText,
  Gauge,
  Hash,
  Layers,
  ListChecks,
  ChevronLeft,
  Menu,
  PhoneCall,
  PlayCircle,
  Plug,
  ScrollText,
  TrendingUp,
  User,
  Users,
} from "lucide-react";
import { NavRail, type NavGroup } from "@/components/ui/NavRail";
import { LogoMark } from "@/components/ui/VoicEraMark";
import { ProfileMenu } from "@/components/ui/ProfileMenu";
import { useAuth } from "@/components/AuthProvider";
import { isOrgAdmin } from "@/lib/auth-storage";
import { useWalkthrough } from "@/components/walkthrough";
import { usePermissions } from "@/components/PermissionsProvider";

const iconClass = "size-[17px] shrink-0";
const SIDEBAR_EXPANDED_KEY = "voicera_sidebar_expanded";

/** Pages opened from inside a section. On a phone, where the sidebar is
 * hidden, the top bar shows a link back to the page they were opened from,
 * in place of the logo, so the menu button never moves. */
const PARENT_PAGES: { match: RegExp; href: string; label: string }[] = [
  { match: /^\/(package-builder|agent-creation)$/, href: "/new-agent", label: "New agent" },
  { match: /^\/(new-agent|agent-builder)$/, href: "/dashboard", label: "Agents" },
  { match: /^\/agents\/[^/]+\/edit$/, href: "/dashboard", label: "Agents" },
];

export function AppSidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const { session, signOut } = useAuth();
  const { restart: restartWalkthrough } = useWalkthrough();
  const { can, me } = usePermissions();

  const [expanded, setExpanded] = useState(() => {
    if (typeof window === "undefined") return true;
    const stored = window.localStorage.getItem(SIDEBAR_EXPANDED_KEY);
    return stored === null ? true : stored === "1";
  });

  // The phone menu stays open only on the page it was opened from, so any
  // navigation (a nav item, the profile menu, the browser's back button) closes it.
  const [menuOpenedAt, setMenuOpenedAt] = useState<string | null>(null);
  // Forget the page it was opened on once we've left it, so coming back
  // (with the browser's back button, say) doesn't open it again.
  if (menuOpenedAt !== null && menuOpenedAt !== pathname) setMenuOpenedAt(null);
  const menuOpen = menuOpenedAt === pathname;
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const closeMenu = () => {
    setMenuOpenedAt(null);
    menuButtonRef.current?.focus();
  };

  useEffect(() => {
    if (!menuOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMenuOpenedAt(null);
        menuButtonRef.current?.focus();
      }
    };
    // The menu only exists below md; widening past it (rotating a tablet)
    // closes it so the page doesn't stay scroll-locked behind a hidden menu.
    const desktop = window.matchMedia("(min-width: 768px)");
    const onDesktop = () => {
      if (desktop.matches) setMenuOpenedAt(null);
    };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", onKeyDown);
    desktop.addEventListener("change", onDesktop);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", onKeyDown);
      desktop.removeEventListener("change", onDesktop);
    };
  }, [menuOpen]);

  function toggleExpanded() {
    setExpanded((prev) => {
      const next = !prev;
      window.localStorage.setItem(SIDEBAR_EXPANDED_KEY, next ? "1" : "0");
      return next;
    });
  }

  const isRoute = (path: string) => pathname === path;
  const isAdmin = isOrgAdmin(session);

  const groups: NavGroup[] = [
    {
      label: "Build",
      items: [
        {
          // Every way to build lives behind Agents › New agent: the Package
          // Builder (a prompt or a package) or a blank agent.
          key: "dash",
          label: "Agents",
          icon: <User className={iconClass} strokeWidth={1.8} />,
          active:
            isRoute("/dashboard") ||
            isRoute("/new-agent") ||
            isRoute("/package-builder") ||
            isRoute("/agent-builder") ||
            isRoute("/agent-creation"),
          onClick: () => router.push("/dashboard"),
          tourId: "nav-agents",
        },
        {
          key: "numbers",
          label: "Numbers",
          icon: <Hash className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/numbers"),
          onClick: () => router.push("/numbers"),
          tourId: "nav-numbers",
        },
        {
          key: "kb",
          label: "Knowledge Base",
          icon: <BookOpen className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/knowledge-base"),
          onClick: () => router.push("/knowledge-base"),
          tourId: "nav-kb",
        },
        {
          key: "contact-lists",
          label: "Contact Lists",
          icon: <ListChecks className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/contact-lists"),
          onClick: () => router.push("/contact-lists"),
        },
        {
          key: "batches",
          label: "Campaigns",
          icon: <Layers className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/batches"),
          onClick: () => router.push("/batches"),
          tourId: "nav-campaigns",
        },
        {
          key: "history",
          label: "History",
          icon: <Clock className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/history"),
          onClick: () => router.push("/history"),
          tourId: "nav-history",
        },
        {
          key: "analytics",
          label: "Analytics",
          icon: <TrendingUp className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/analytics"),
          onClick: () => router.push("/analytics"),
          tourId: "nav-analytics",
        },
        {
          key: "telemetry",
          label: "Telemetry",
          icon: <Activity className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/telemetry"),
          onClick: () => router.push("/telemetry"),
          tourId: "nav-telemetry",
        },
      ],
    },
    ...(can("platform:manage")
      ? [
          {
            // VoicEra operators only: adopters and platform-wide audit.
            label: "Platform",
            items: [
              { key: "platform-adopters", label: "Adopters", path: "/platform/adopters", icon: Building2 },
              { key: "platform-audit", label: "Platform audit", path: "/platform/audit", icon: ScrollText },
              { key: "platform-callbacks", label: "Demo requests", path: "/platform/callbacks", icon: PhoneCall },
            ].map(({ key, label, path, icon: Icon }) => ({
              key,
              label,
              icon: <Icon className={iconClass} strokeWidth={1.8} />,
              active: isRoute(path),
              onClick: () => router.push(path),
            })),
          },
        ]
      : []),
    {
      label: "Workspace",
      items: [
        {
          key: "sandbox",
          label: "Your sandbox",
          icon: <Gauge className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/sandbox"),
          onClick: () => router.push("/sandbox"),
          tourId: "nav-sandbox",
        },
        {
          key: "members",
          label: "Members",
          icon: <Users className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/members"),
          onClick: () => router.push("/members"),
          tourId: "nav-members",
        },
        {
          key: "integrations",
          label: "Integrations",
          icon: <Plug className={iconClass} strokeWidth={1.8} />,
          active: isRoute("/integrations"),
          onClick: () => router.push("/integrations"),
          tourId: "nav-integrations",
        },
        ...(isAdmin
          ? [
              {
                key: "audit-log",
                label: "Audit log",
                icon: <ScrollText className={iconClass} strokeWidth={1.8} />,
                active: isRoute("/audit-log"),
                onClick: () => router.push("/audit-log"),
              },
            ]
          : []),
      ],
    },
  ];

  // Hide what the signed-in role can't use (the API enforces it regardless).
  const ITEM_PERMISSION: Record<string, string> = {
    "package-builder": "agents:write",
    "agent-builder": "copilot:use",
    dash: "agents:read",
    "contact-lists": "lists:read",
    numbers: "numbers:read",
    kb: "knowledge:read",
    batches: "campaigns:read",
    history: "calls:read",
    analytics: "analytics:read",
    telemetry: "telemetry:read",
    members: "members:read",
    integrations: "integrations:read",
  };
  const visibleGroups = groups
    .map((g) => ({ ...g, items: g.items.filter((item) => !ITEM_PERMISSION[item.key] || can(ITEM_PERMISSION[item.key]!)) }))
    .filter((g) => g.items.length > 0);

  const footer = (drawer: boolean) => {
    const footerButton = `flex w-full cursor-pointer items-center gap-[11px] rounded-v-md px-[11px] text-left font-medium transition-colors duration-[120ms] hover:bg-v-soft ${
      drawer ? "py-2.5 text-[15px]" : "py-1.5 text-[13.5px]"
    }`;
    const showLabels = drawer || expanded;
    const go = (path: string) => () => {
      if (drawer) setMenuOpenedAt(null);
      router.push(path);
    };
    return (
      <>
        <button
          type="button"
          title="Walkthrough"
          onClick={() => {
            if (drawer) setMenuOpenedAt(null);
            restartWalkthrough();
            router.push("/dashboard");
          }}
          className={`${footerButton} text-v-accent`}
        >
          <PlayCircle className={iconClass} strokeWidth={1.8} />
          {showLabels ? <span>Walkthrough</span> : null}
        </button>
        <button
          type="button"
          title="Docs"
          onClick={() => window.open("https://voicera.mintlify.app/docs/guides", "_blank")}
          className={`${footerButton} text-v-body hover:text-v-fg`}
        >
          <FileText className={iconClass} strokeWidth={1.8} />
          {showLabels ? <span>Docs</span> : null}
        </button>
        <ProfileMenu
          name={session?.name?.trim() || "User"}
          email={session?.email ?? ""}
          org={session?.orgName ?? ""}
          orgId={session?.orgId ?? ""}
          role={me?.role ?? session?.role ?? "member"}
          expanded={showLabels}
          onAccount={go("/account")}
          onRoles={go("/account?tab=roles")}
          onMembers={go("/members")}
          onSignOut={signOut}
        />
      </>
    );
  };

  // In the phone menu a tap on the current page's item closes the menu too.
  const drawerGroups = visibleGroups.map((g) => ({
    ...g,
    items: g.items.map((item) => ({
      ...item,
      onClick: () => {
        setMenuOpenedAt(null);
        item.onClick?.();
      },
    })),
  }));

  const parentPage = PARENT_PAGES.find((p) => p.match.test(pathname));
  const menuButton = (
    <button
      ref={menuButtonRef}
      type="button"
      onClick={() => setMenuOpenedAt(pathname)}
      aria-label="Open menu"
      aria-expanded={menuOpen}
      className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-v-md text-v-fg transition-colors duration-[120ms] hover:bg-v-soft"
    >
      <Menu className="size-5" strokeWidth={1.8} />
    </button>
  );

  return (
    <>
      <div className="hidden h-full md:block">
        <NavRail
          groups={visibleGroups}
          expanded={expanded}
          onToggleExpanded={toggleExpanded}
          onBrandClick={() => router.push("/dashboard")}
          footer={footer(false)}
        />
      </div>

      <header className="flex h-14 items-center gap-1 border-b border-v-line bg-v-panel px-2 md:hidden">
        {menuButton}
        {parentPage ? (
          <button
            type="button"
            onClick={() => router.push(parentPage.href)}
            aria-label={`Back to ${parentPage.label}`}
            className="flex h-11 min-w-0 cursor-pointer items-center gap-1 rounded-v-md pl-1 pr-3 text-[15px] font-semibold text-v-fg transition-colors duration-[120ms] hover:bg-v-soft"
          >
            <ChevronLeft className="size-5 shrink-0" strokeWidth={2} />
            <span className="truncate">{parentPage.label}</span>
          </button>
        ) : (
          <button
            type="button"
            onClick={() => router.push("/dashboard")}
            className="flex h-11 cursor-pointer items-center gap-2.5 rounded-v-md px-1.5 text-v-fg"
          >
            <LogoMark size={24} />
            <span className="text-[17px] font-extrabold tracking-[-.3px]">VoicEra</span>
          </button>
        )}
      </header>

      <AnimatePresence>
        {menuOpen ? (
          <motion.div
            key="menu-overlay"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="fixed inset-0 z-[80] bg-[var(--v-overlay)] md:hidden"
            onClick={closeMenu}
          >
            <motion.div
              key="menu-panel"
              role="dialog"
              aria-modal="true"
              aria-label="Menu"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 380, damping: 38 }}
              className="fixed inset-y-0 left-0 shadow-2xl"
              onClick={(e) => e.stopPropagation()}
            >
              <NavRail
                drawer
                groups={drawerGroups}
                expanded
                onToggleExpanded={closeMenu}
                onBrandClick={() => {
                  setMenuOpenedAt(null);
                  router.push("/dashboard");
                }}
                footer={footer(true)}
              />
            </motion.div>
          </motion.div>
        ) : null}
      </AnimatePresence>
    </>
  );
}
