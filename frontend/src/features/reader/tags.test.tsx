import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { TagBadges, normalizeTags } from './tags';

describe('tags', () => {
  it('归一化数组、中文分隔符与方括号字符串', () => {
    expect(normalizeTags(undefined)).toEqual([]);
    expect(normalizeTags([' 历史 ', '', '同人'])).toEqual(['历史', '同人']);
    expect(normalizeTags('[历史，同人；军事]')).toEqual(['历史', '同人', '军事']);
    expect(normalizeTags('a, b; c、d')).toEqual(['a', 'b', 'c', 'd']);
  });

  it('渲染标签徽标并过滤空白', () => {
    render(<TagBadges meta={{ tags: '历史， 同人' }} />);
    expect(screen.getByText('历史')).toHaveClass('tag-badge');
    expect(screen.getByText('同人')).toHaveClass('tag-badge');
  });
});
