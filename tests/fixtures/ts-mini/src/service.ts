export class Service {
  save(value: string): number {
    return value.length
  }
}

export function createService(): Service {
  return new Service()
}
