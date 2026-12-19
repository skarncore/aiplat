#include "math.hpp"
#include <vector>

int helper(int x) {
    return x + 1;
}

int main() {
    demo::Calculator calc = demo::Calculator(2);
    int result = calc.add(demo::twice(3));
    return helper(result);
}
