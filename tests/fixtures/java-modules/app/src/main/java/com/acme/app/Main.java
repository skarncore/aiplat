package com.acme.app;

import com.acme.core.CoreService;
import com.acme.shared.Util;

public class Main {
    public String run() {
        CoreService service = new CoreService();
        return new Util().appLabel() + service.run();
    }

    public static void main(String[] args) {
        new Main().run();
    }
}
