package com.acme.core;

import com.acme.shared.Util;

public class CoreService {
    public String run() {
        return new Util().coreLabel();
    }
}
