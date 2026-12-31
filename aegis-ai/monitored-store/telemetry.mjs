import { createApplicationTelemetry, registeredIdentity } from '../shared/application-telemetry.mjs';
export { collectorEndpoint } from '../shared/application-telemetry.mjs';

export const identity = registeredIdentity('aegis-demo-store');
export const operations = Object.freeze({
  register: 'authentication', login: 'authentication', logout: 'authentication',
  catalog_view: 'catalog', cart_update: 'cart', order_place: 'order',
});

export function createTelemetry(db, options) {
  return createApplicationTelemetry(db, { ...options, identity, operations });
}
