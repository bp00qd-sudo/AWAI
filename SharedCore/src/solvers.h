#pragma once
#include <string>

struct Solution {
    std::string tool;
    std::string answer;
};
Solution solve(const std::string &mode, const std::string &input);
Solution balance(const std::string &equation);
Solution molarMass(const std::string &formula);
