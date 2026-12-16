# Hosted endpoints: who calls them, and where to host them

Covers SCRUM-14 (callers) and SCRUM-17 (hosting options) under SCRUM-12. Researched December 2026.

## SCRUM-14: Who would call a hosted endpoint, and why

| # | Caller | Why they need an endpoint | Endpoint they'd use |
|---|---|---|---|
| 1 | Our advisor, capstone reviewers and demo viewers | To try the library from a browser without installing Python, Ollama or an API key. | The existing demo UI: `GET /api/scenarios`, `POST /api/scenarios/{id}/run`, `POST /api/live/run` |
| 2 | Apps not written in Python (a JS frontend, the Kotlin/JVM code we're moving away from, scripts in other languages) | The library is now Python-only, so other languages can only reach it over HTTP. | New: `POST /extract` taking a schema, an output format (JSON/YAML/XML/CSV) and a document; returns the validated result or the recorded attempts |
| 3 | Non-technical users defining their own formats (if we take on the custom-formats direction) | They can't write a Pydantic class. They need a UI that sends a format definition and a document to a server. | Same `POST /extract`, plus possibly `POST /formats/validate` to check a format before running it |

**Callers who don't need a hosted endpoint:**

- **Python developers.** They `pip install` the library and call `TypedLLM` directly. An endpoint adds latency and gives them nothing.
- **Our own benchmark runs (CUAD, batch experiments).** These are long batch jobs. They're cheaper and simpler to run locally or as one-off jobs than through a web request.
- **CI.** Tests use `TestClient` in the same process.

**What this means for hosting:**

- **Long requests.** One call can make several LLM attempts and chunk a long document, so a request can take minutes. The host's request timeout matters more than raw compute.
- **Low, bursty traffic.** Mostly demos and occasional use. Scale-to-zero saves money, but a cold start during a live demo looks bad.
- **No local models when hosted.** Ollama needs more RAM than free CPU tiers give and is slow without a GPU. The hosted demo should call Gemini or OpenAI, with the key kept as a server-side secret.
- **Every request costs tokens.** A public endpoint needs a rate limit or a simple access key so strangers can't run up our API bill.
- **The thin-adapter rule.** Following `py-wrapper-library/api/README.md`, the endpoint only wraps `TypedLLM`; validation and retry logic stay in the library.

## SCRUM-17: Hosting options compared

All of these run the FastAPI app from a Dockerfile or a Python buildpack. Prices are USD and change often. Items marked "verify" came from third-party sources or conflicting reports.

| Option | Free tier | Cheapest paid | Max request time | Idle behaviour / cold start | Notes |
|---|---|---|---|---|---|
| **Google Cloud Run** | 2M requests/month plus a monthly vCPU-second and GiB-second allowance (sources disagree: 180k–240k vCPU-s) | Pay per use, about $0.000018 per vCPU-second beyond the free tier | Up to 60 min (default 5 min, configurable) | Scales to zero; cold start of a few seconds. Can keep 1 instance warm for a paid demo | Same Google account as Gemini; education credits may apply. Requires a billing account |
| **Render** | 750 instance-hours/month | ~$7/month always-on instance (verify) | Long (reported 100 min; verify) | Free services sleep after 15 min idle; waking takes about 1 min | Simplest Git-push deploy. Free-tier sleep is bad for live demos |
| **Railway** | About $1/month of usage credit after the trial (verify) | Hobby $5/month including $5 of usage | Reported 15 min (verify) | Always on while within credit | Easy deploy; may need a credit card even on Hobby (verify) |
| **Fly.io** | No free plan | Usage-based; ~$5–6/month for shared-cpu-1x with 1 GB running all the time | No fixed cap found (verify) | Machines can auto-stop and start; cold start of a few seconds | More CLI setup |
| **Vercel** | Hobby (free, non-commercial) | Pro $20/user/month | 300 s on Hobby; 800 s on Pro | Serverless; cold starts | 5 min may be too short for long documents with retries |
| **AWS Lambda** | 12-month and always-free allowances | Pay per use | Function URL: function limit (15 min, possibly 30 now; verify). Through API Gateway: 29–30 s | Cold starts; FastAPI needs an adapter (Mangum) | API Gateway's 30 s limit rules it out; function URLs avoid it. Most setup work |
| **Hugging Face Spaces** | CPU Basic, but mid-2026 forum reports say free Docker Spaces now need PRO (verify) | PRO $9/month | Not documented | Sleeps after inactivity | Unreliable free tier right now; not recommended |

### Recommendation

**Google Cloud Run** for both the demo and a future `/extract` API:

- Its 60-minute timeout comfortably fits multi-attempt calls on long documents.
- At our traffic the free tier probably covers everything, and it scales to zero between demos.
- It runs the existing FastAPI app from a Dockerfile with no code changes.
- We already use Gemini, so billing and keys are in one Google account.

Before an important demo, set `min-instances=1` for that day, or send one request beforehand to avoid a cold start.

**Fallback:** Render's paid instance (~$7/month) if we want the simplest possible setup and an always-on demo.

**Avoid:** Lambda behind API Gateway and Vercel Hobby (timeouts too short), and Hugging Face Spaces (unclear free tier).

### Open questions for the team

- Does the advisor want a public API, or only a hosted demo? (This decides whether we build `POST /extract` now.)
- Who pays the LLM API bill for a public endpoint, and what rate limit do we set?
- Do we have Google Cloud education credits through the school?

## Sources

- [Cloud Run pricing](https://cloud.google.com/run/pricing)
- [Render: do apps sleep or have cold starts](https://render.com/articles/do-render-apps-sleep-or-have-cold-starts)
- [Render free tier docs](https://render.com/docs/free)
- [Railway vs Fly.io comparison (Railway docs)](https://docs.railway.com/platform/compare-to-fly)
- [Railway vs Fly.io pricing (Render article)](https://render.com/articles/railway-vs-fly-io)
- [Vercel function duration limits](https://vercel.com/docs/functions/configuring-functions/duration)
- [Vercel functions limits](https://vercel.com/docs/functions/limits)
- [AWS: 30-minute Lambda timeout announcement](https://aws.amazon.com/blogs/compute/announcing-30-minute-timeout-for-on-demand-aws-lambda-event-functions/)
- [AWS: API Gateway integration timeout](https://aws.amazon.com/about-aws/whats-new/2024/06/amazon-api-gateway-integration-timeout-limit-29-seconds)
- [Hugging Face Spaces overview](https://huggingface.co/docs/hub/en/spaces-overview)
- [HF forum: free CPU Basic restrictions](https://discuss.huggingface.co/t/official-community-complaint-revert-free-cpu-basic-spaces-and-remove-anti-developer-sdk-restrictions/177703)
