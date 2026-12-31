-- A book whose chapters are separate PDF files: documents sharing book_title form one book, read in book_seq order.
ALTER TABLE document ADD COLUMN book_title TEXT;
ALTER TABLE document ADD COLUMN book_seq INTEGER
