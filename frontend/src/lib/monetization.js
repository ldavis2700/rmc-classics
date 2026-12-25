const DEFAULT_FOUNDING_PILOT_URL = "https://rmc-classics-founding-pilot-ashy.vercel.app/";

function validatedHttpsUrl(rawUrl) {
  if (typeof rawUrl !== "string" || /[\u0000-\u001f\u007f\\]/.test(rawUrl)) return null;
  const url = rawUrl.trim();
  if (!/^https:\/\//i.test(url)) return null;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" || !parsed.hostname || parsed.username || parsed.password) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

export const MONETIZATION = {
  foundingPilotUrl: validatedHttpsUrl(process.env.REACT_APP_FOUNDING_PILOT_URL) || DEFAULT_FOUNDING_PILOT_URL,
  sponsorEnabled: process.env.REACT_APP_SPONSOR_ENABLED === "true",
  sponsorName: process.env.REACT_APP_SPONSOR_NAME || "",
  sponsorCopy: process.env.REACT_APP_SPONSOR_COPY || "",
  sponsorUrl: process.env.REACT_APP_SPONSOR_URL || "",
  affiliateEnabled: process.env.REACT_APP_AFFILIATE_ENABLED === "true",
  affiliateName: process.env.REACT_APP_AFFILIATE_NAME || "",
  affiliateCopy: process.env.REACT_APP_AFFILIATE_COPY || "",
  affiliateUrl: process.env.REACT_APP_AFFILIATE_URL || "",
};

/** Select only the explicitly enabled campaign; invalid sponsors do not activate affiliates. */
export function getActiveCampaign(config = MONETIZATION) {
  const type = config.sponsorEnabled === true
    ? "sponsor"
    : config.affiliateEnabled === true ? "affiliate" : null;
  if (!type) return null;
  const name = typeof config[type + "Name"] === "string" ? config[type + "Name"].trim() : "";
  const url = validatedHttpsUrl(config[type + "Url"]);
  if (!name || !url) return null;
  return { type, name, copy: typeof config[type + "Copy"] === "string" ? config[type + "Copy"] : "", url };
}

const AD_PREFERENCE_KEY = "rmc_ad_preference_v1";

// Retain an explicit choice for this tab if browser persistence is unavailable.
let sessionAdPreference = null;

export function getAdPreference() {
  if (typeof window === "undefined") return "contextual";
  if (sessionAdPreference !== null) return sessionAdPreference;
  try {
    return window.localStorage.getItem(AD_PREFERENCE_KEY) === "personalized" ? "personalized" : "contextual";
  } catch {
    return "contextual";
  }
}

/** Returns whether the choice was persisted, rather than only retained for this tab. */
export function setAdPreference(preference) {
  if (typeof window === "undefined") return false;
  const normalized = preference === "personalized" ? "personalized" : "contextual";
  try {
    window.localStorage.setItem(AD_PREFERENCE_KEY, normalized);
    sessionAdPreference = null;
    return true;
  } catch {
    sessionAdPreference = normalized;
    return false;
  }
}

export const REVENUE_CHANNELS = [
  { name: "Streak Freeze Packs", status: "check in app", detail: "Five one-time streak protections. Check Profile in the mobile app for availability and your store’s price", action: "freeze_pack" },
  { name: "Founding Membership", status: "interest only", detail: "Help shape optional member benefits through our interest pilot. No paid membership is offered here", action: "founding_pilot" },
  { name: "Sponsor Placements", status: "inquire", detail: "Request a placement preview. Scope and availability require confirmation" },
  { name: "Affiliate Offers", status: "inquire", detail: "Discuss a potential partner offer. Approval and availability require confirmation" },
  { name: "Cosmetic Theme Packs", status: "planned", detail: "Non-competitive visual upgrades" },
  { name: "Tournament Passes", status: "planned", detail: "Optional paid events and leagues" },
  { name: "Physical Merchandise", status: "planned", detail: "Retro apparel and collectibles" },
  { name: "Gift Memberships", status: "planned", detail: "Player-to-player gifting" },
  { name: "Game & Brand Licensing", status: "planned", detail: "Business and event licensing" },
];
