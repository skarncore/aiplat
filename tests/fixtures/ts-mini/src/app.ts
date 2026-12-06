import { createService, Service } from "./service"

export function run(): number {
  const service: Service = createService()
  return service.save("x")
}
