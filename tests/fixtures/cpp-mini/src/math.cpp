#include "math.hpp"

namespace demo {

Calculator::Calculator(int base) : base_(base) {}

int Calculator::add(int value) const {
    return base_ + value;
}

int Scientific::square(int value) const {
    return value * value;
}

int twice(int x) {
    return x * 2;
}

}  // namespace demo
