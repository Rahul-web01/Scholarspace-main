/* Site settings you may need to change.
 * uploadsUrl:   the web app URL of tools/uploads/Code.gs (Deploy > Web app > URL ending in /exec).
 *               Leave it empty and the Contribute page falls back to sending files by email.
 * searchApiUrl: base URL of the Java search API (search-api/, e.g. "https://scholarspace-api.onrender.com").
 *               Leave it empty to use the Vercel function at /api/search. If the Java API fails, the page
 *               falls back to /api/search automatically.
 * goatcounter:  your GoatCounter site code (the "xyz" in xyz.goatcounter.com) for free, cookie-free visitor
 *               counts and "searches with no results" events. Leave it empty for no analytics.
 * answers:      ask for a short AI answer with citations (needs GROQ_API_KEY or GEMINI_API_KEY on the server;
 *               without a key the page simply shows the key points). */
window.SS_CONFIG = {
  uploadsUrl: "",
  searchApiUrl: "",
  goatcounter: "",
  answers: true
};
