package com.example;

public interface Repository<T> {
    void save(T item);

    T findById(String id);
}
