package com.example

import com.example.util.Formatter

interface Greeter {
    fun greet(name: String): String
}

data class User(val name: String)

class App(private val formatter: Formatter) : Greeter {
    override fun greet(name: String): String {
        val user = User(name)
        return formatter.format(user.name)
    }

    companion object {
        fun create(): App = App(Formatter())
    }
}

object Registry {
    fun register(app: App) {
        app.greet("world")
    }
}

fun App.greetTwice(name: String): String = greet(name) + greet(name)
