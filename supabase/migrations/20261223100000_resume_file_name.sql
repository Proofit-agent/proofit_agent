-- 어떤 파일로 등록한 이력서인지 보여 줄 이름. 원본 파일은 저장하지 않는다. 직접 입력했거나 이전에 저장한 이력서는 비어 있다.
alter table proofit_private.saved_resumes add column if not exists file_name text
    check (char_length(file_name) between 1 and 200);
