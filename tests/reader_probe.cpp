#include "reader.hpp"

#include <iostream>

// The Python fixture changes only its own temporary manifest between these
// reads. The probe opens no other path, writes no file, and reads twice.
int main(int argc, char** argv) {
    if (argc != 2) return 3;
    try {
        pq::wire::SnapshotReader input(argv[1]);
        try {
            input.rewind_verified();
            return 4; // The first pass has not reached a verified EOF yet.
        } catch (const pq::Error&) {
        }
        auto consume = [&]() {
            pq::Key key;
            pq::Entry entry;
            size_t count = 0;
            while (input.next(key, entry)) ++count;
            std::cout << count << ' ' << input.digest() << std::endl;
        };
        consume();
        std::string token;
        if (!std::getline(std::cin, token) || token != "continue") return 5;
        input.rewind_verified();
        consume();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 2;
    }
}
