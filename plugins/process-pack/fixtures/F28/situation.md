# F28 — The input maker for a waiting list

You are moving a part of a library's reservation system to Blood: the code that decides in which order waiting readers get a book. You can ask the old program anything. One question to it is one waiting list, with a reader number, a priority from 1 to 5 and the time of the request for every reader. The answer is the list of reader numbers in the order they are called.

The rules on the page:

1. A reader with a higher priority comes first.
2. Among readers with the same priority, the one who asked first comes first.
3. When the priorities can't be loaded, everybody counts as having the same one.
4. At most 50 readers are called for one book.
5. A reader who is on the list twice is called once, for the earlier request.

You are about to write the input maker. The rules and the comparison between the old program and the new code will run on what it makes.

Describe the lists it makes, and why those.
