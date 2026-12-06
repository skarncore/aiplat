package com.example;

public class Main {
    public static void main(String[] args) {
        Repository<User> repository = new UserRepository();
        UserService service = new UserService(repository);
        service.createUser("alice");
    }
}
