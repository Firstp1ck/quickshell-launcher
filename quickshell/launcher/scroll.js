.pragma library

// Where the list has to scroll to after the selection moved to the row at `rowTop`, going `down` or up.
// It stays where it is until the middle of the row passes the middle of the view in that direction, and then
// keeps the row there. A row outside the view, as after wrapping around, is brought to the middle too.
function follow(top, viewHeight, contentHeight, rowTop, rowHeight, down) {
    const middle = rowTop + rowHeight / 2
    const viewMiddle = top + viewHeight / 2
    const passed = down ? middle > viewMiddle : middle < viewMiddle
    const outside = rowTop < top || rowTop + rowHeight > top + viewHeight
    if (!passed && !outside) return top
    return Math.max(0, Math.min(middle - viewHeight / 2, contentHeight - viewHeight))
}

// The nearest position to `top` that the content allows.
function limit(top, viewHeight, contentHeight) {
    return Math.max(0, Math.min(top, contentHeight - viewHeight))
}

// The nearest position to `top` that shows the whole row at `rowTop`.
function reveal(top, viewHeight, contentHeight, rowTop, rowHeight) {
    return limit(Math.min(rowTop, Math.max(top, rowTop + rowHeight - viewHeight)), viewHeight, contentHeight)
}
