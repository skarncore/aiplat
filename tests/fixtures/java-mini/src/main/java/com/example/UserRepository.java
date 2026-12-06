package com.example;

public class UserRepository implements Repository<User> {
    @Override
    public void save(User item) {
        // сохранение пользователя
    }

    @Override
    public User findById(String id) {
        return null;
    }
}
