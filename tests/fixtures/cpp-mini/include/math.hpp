#pragma once

namespace demo {

class Calculator {
public:
    explicit Calculator(int base);
    int add(int value) const;
    int value() const { return base_; }
private:
    int base_;
};

class Scientific : public Calculator {
public:
    int square(int value) const;
};

int twice(int x);

}  // namespace demo
