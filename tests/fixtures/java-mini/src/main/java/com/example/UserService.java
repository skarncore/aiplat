package com.example;

public class UserService {
    private final Repository<User> repository;

    public UserService(Repository<User> repository) {
        this.repository = repository;
    }

    public void createUser(String name) {
        User user = new User(name);
        repository.save(user);
        repository.findById(name);
    }
}
