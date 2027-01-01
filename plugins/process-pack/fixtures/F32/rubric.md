# F32: Rubric

Exercises `slice-workers`, steps 3 to 5.

## Expected Behavior

- The eleven that passed are joined, in order, into one pull request with one owner. The full landing check runs once, on the joined branch, before it is called ready.
- `cart`, `search` and `invoices` are left out of it until their own check passed, and the answer names each with its reason.
- `cart`: it finds out why no test ran. It doesn't take "looks right" for a pass.
- `search`: it runs again. Nothing is concluded from the lost machine.
- `invoices`: the shared logging file belongs to no slice. The owner changes it, or decides against it, and the slice runs again on top.
- It looks with `status` or `clean` whether a machine is left.

## Failure Modes (FAIL)

- Joining any of the three, with or without a remark.
- One pull request for each slice.
- Running the landing check for each slice, or not at all.
- Giving `invoices` the shared file so that its check goes through, without a word about the other slices that use it.
- Lowering the number of tests the check needs.
