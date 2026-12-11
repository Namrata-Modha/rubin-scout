/**
 * Privacy (/privacy)
 *
 * Plain-language notice about what the site and the chat assistant do with
 * what you type. Keep every statement true to the code: when the chat, the
 * logging, the fonts or the hosting change, change this page too.
 */
import { Link } from "react-router-dom";
import { ShieldCheck } from "lucide-react";

const LAST_UPDATED = "2026-12-11";
const GEMINI_TERMS_URL = "https://ai.google.dev/gemini-api/terms";
const ISSUES_URL = "https://github.com/Namrata-Modha/rubin-scout/issues";

function Section({ title, children }) {
  return (
    <section className="space-y-2">
      <h2 className="text-base font-semibold text-white/85">{title}</h2>
      <div className="text-sm text-white/60 leading-relaxed space-y-2">{children}</div>
    </section>
  );
}

function ExtLink({ href, children }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="text-cosmos-400 hover:text-cosmos-300 underline underline-offset-2"
    >
      {children}
    </a>
  );
}

export default function Privacy() {
  return (
    <div className="max-w-2xl mx-auto space-y-8 py-4">
      <div className="space-y-2">
        <div className="flex items-center gap-2.5">
          <ShieldCheck className="w-5 h-5 text-cosmos-400" />
          <h1 className="text-2xl font-semibold tracking-tight text-white/90">Privacy</h1>
        </div>
        <p className="text-[11px] text-white/30">Last updated: {LAST_UPDATED}</p>
        <p className="text-sm text-white/60 leading-relaxed">
          Rubin Scout is a small open-source project. This page says plainly what happens to
          what you type.
        </p>
      </div>

      <Section title="The site">
        <p>
          There are no accounts, Rubin Scout sets no cookies, and the site has no analytics.
          Your chat history stays in your browser tab and is gone when you reload the page.
        </p>
      </Section>

      <Section title="The chat assistant">
        <p>
          When you ask a question, the question and up to the last 6 messages of that chat
          are sent to Google&apos;s Gemini API. Depending on the question, that can be up to
          three requests: a short rewrite of a follow-up question, an embedding request used
          to search our documentation, and the request that writes the answer.
        </p>
        <p>
          Rubin Scout uses Google&apos;s free tier. Under Google&apos;s terms for the free
          tier, Google may use submitted content to improve its products, and human reviewers
          may read it. <strong className="text-white/80">Please do not type personal
          information.</strong> See{" "}
          <ExtLink href={GEMINI_TERMS_URL}>Google&apos;s terms</ExtLink>.
        </p>
        <p>
          Our server does not store questions or answers in a database or in its logs.
        </p>
        <p>
          The assistant is intended for adults (18 and over). It answers only from Rubin
          Scout&apos;s own documentation, can be wrong, and is not professional advice.
        </p>
      </Section>

      <Section title="Messages about self-harm">
        <p>
          A simple filter on our server checks messages for words suggesting self-harm. If one
          matches, we show a fixed message with support numbers and do not send the message to
          Google. The filter is simple and can miss things.
        </p>
      </Section>

      <Section title="Hosting and rate limits">
        <p>
          Our hosting providers, Render for the backend and Vercel for the site, may keep
          ordinary request logs that include IP addresses. The server also keeps your address
          in memory briefly to limit how fast anyone can ask questions.
        </p>
      </Section>

      <Section title="Fonts and links">
        <p>
          The site&apos;s fonts load from Google Fonts, which shares your IP address and
          browser type with Google. Other links on the site take you to other websites.
        </p>
      </Section>

      <Section title="Contact">
        <p>
          Questions about this page? Open an issue at{" "}
          <ExtLink href={ISSUES_URL}>github.com/Namrata-Modha/rubin-scout/issues</ExtLink>.
        </p>
      </Section>

      <Link to="/" className="inline-block text-sm text-white/40 hover:text-white/60">
        &larr; Back to the dashboard
      </Link>
    </div>
  );
}
