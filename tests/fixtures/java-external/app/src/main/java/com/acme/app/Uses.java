package com.acme.app;

import com.ext.Greeter;

public class Uses {
    public String hello() {
        return new Greeter().greet();
    }
}
