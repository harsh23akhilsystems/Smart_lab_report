import { Button } from "../../components/ui";

/** Real pages of a report made from made-up data, and a button that builds the full sample. */
export function SampleReport({ csrf, hospitalId = "" }: { csrf: string; hospitalId?: string }) {
  return (
    <aside aria-labelledby="sample-title" className="lg:pt-2">
      <div aria-hidden className="relative mx-auto h-72 w-64">
        <img src="/static/img/preview/overview.webp" alt="" width={520} height={735} className="absolute right-0 top-6 w-44 rounded-lg shadow-lg ring-1 ring-slate-200" />
        <img src="/static/img/preview/cover.webp" alt="" width={520} height={735} className="absolute left-0 top-0 w-44 rounded-lg shadow-xl" />
      </div>
      <h2 id="sample-title" className="mt-4 text-base font-bold">What you will get</h2>
      <ul className="mt-2 list-disc space-y-1.5 pl-4 text-sm text-slate-700 marker:text-royal">
        <li>Every result marked normal, borderline or outside the range</li>
        <li>Food and lifestyle guidance based on your results</li>
        <li>Questions to ask your doctor</li>
        <li>A PDF to download and share</li>
      </ul>
      <form method="post" action="/demo/sample-report" className="mt-4">
        <input type="hidden" name="csrf_token" value={csrf} />
        {hospitalId && <input type="hidden" name="hospitalId" value={hospitalId} />}
        <Button type="submit" variant="secondary" className="w-full">See a sample report</Button>
      </form>
    </aside>
  );
}
