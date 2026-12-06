// Минимальный стаб @opencode/plugin для CI.
// Настоящий API предоставляет OpenCode в рантайме; здесь важно, что модуль
// загружается и что плагин объявляет ожидаемый контракт.

export const Plugin = {
  define(definition) {
    if (!definition || typeof definition !== "object") {
      throw new TypeError("Plugin.define ожидает объект")
    }
    if (typeof definition.setup !== "function") {
      throw new TypeError("у плагина должен быть setup()")
    }
    return definition
  },
}
