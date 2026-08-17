/**
 * Shopify app configuration — JWT-based auth via gateway.
 *
 * No longer uses shopifyApp() or PrismaSessionStorage.
 * Exports an `authenticate` object with the same shape as before
 * so route files only need to change their import source.
 */
import {
  authenticateAdmin,
  authenticateWebhook,
  callAuthBegin,
} from "./utils/auth.server";

export const APP_URL = process.env.SHOPIFY_APP_URL || process.env.HOST || "";

// Drop-in replacement for `shopify.authenticate`
export const authenticate = {
  admin: authenticateAdmin,
  webhook: authenticateWebhook,
};

export { callAuthBegin };
