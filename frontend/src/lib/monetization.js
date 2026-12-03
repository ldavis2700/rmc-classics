export const MONETIZATION = {
  foundingPilotUrl: process.env.REACT_APP_FOUNDING_PILOT_URL || "https://rmc-classics-founding-pilot-ashy.vercel.app/",
  sponsorEnabled: process.env.REACT_APP_SPONSOR_ENABLED === "true",
  sponsorName: process.env.REACT_APP_SPONSOR_NAME || "",
  sponsorCopy: process.env.REACT_APP_SPONSOR_COPY || "",
  sponsorUrl: process.env.REACT_APP_SPONSOR_URL || "",
  affiliateEnabled: process.env.REACT_APP_AFFILIATE_ENABLED === "true",
  affiliateName: process.env.REACT_APP_AFFILIATE_NAME || "",
  affiliateCopy: process.env.REACT_APP_AFFILIATE_COPY || "",
  affiliateUrl: process.env.REACT_APP_AFFILIATE_URL || "",
};

const AD_PREFERENCE_KEY = "rmc_ad_preference_v1";

export function getAdPreference() {
  if (typeof window === "undefined") return "contextual";
  return window.localStorage.getItem(AD_PREFERENCE_KEY) || "contextual";
}

export function setAdPreference(preference) {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(AD_PREFERENCE_KEY, preference === "personalized" ? "personalized" : "contextual");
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
